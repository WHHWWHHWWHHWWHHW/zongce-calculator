import { expect, test } from '@playwright/test'
import { ADMIN, ADMIN_PASSWORD, API, STUDENT_PASSWORD } from './constants'
import { apiLogin, csv, documentRules, firstLogin, pick, uiLogin } from './helpers'

test('审核员更正赛事档次，学生看到审核合计和实际计入分', async ({ page, browser, request }) => {
  const headers = await apiLogin(request)
  const version = await documentRules(request, headers)
  const name = '2080-2081'
  const cls = '测试核分班'
  const username = 'TEST0988'
  const created = await request.post(`${API}/years`, {
    headers,
    data: { name, rule_version_id: version },
  })
  expect(created.ok()).toBeTruthy()
  const year = (await created.json()).id
  const root = `${API}/years/${year}`
  expect(
    (await request.patch(root + '/status', { headers, data: { status: 'open' } })).ok(),
  ).toBeTruthy()
  const users = await request.post(`${API}/users/import`, {
    headers,
    multipart: csv('roster.csv', `学号,姓名,班级,角色\n${username},测试核分学生,${cls},学生`),
  })
  const initial = (await users.json()).created[0].initial_password
  const student = await browser.newPage()
  try {
    await firstLogin(student, username, initial, STUDENT_PASSWORD)
    const login = await request.post(`${API}/auth/login`, {
      data: { username, password: STUDENT_PASSWORD },
    })
    const owner = { Authorization: `Bearer ${(await login.json()).access_token}` }
    async function submit(title: string, option_code: string) {
      const item = await request.post(`${API}/declarations`, {
        headers: owner,
        data: { year_id: year, catalog_code: 'competition', title, option_code },
      })
      expect(item.ok()).toBeTruthy()
      const path = `${API}/declarations/${(await item.json()).id}`
      expect((await request.post(path + '/submit', { headers: owner })).ok()).toBeTruthy()
      return path
    }
    const first = await submit('合成乙项', 'c2_national_3')
    expect(
      (
        await request.post(first + '/review', {
          headers,
          data: { action: 'approve', event_key: '乙赛', work_key: '乙作品', reason: '校验材料' },
        })
      ).ok(),
    ).toBeTruthy()
    await submit('合成甲项', 'college_1')
    await uiLogin(page, ADMIN, ADMIN_PASSWORD)
    await page.goto('/review')
    await pick(page, 'year-select', name)
    await page
      .getByTestId('review-table')
      .getByRole('button', { name: '核定档次或数量' })
      .first()
      .click()
    const dialog = page.getByRole('dialog')
    await dialog.locator('.el-select').click()
    await page.getByRole('option', { name: /一类赛事 国家级 一等奖/ }).click()
    await dialog.getByPlaceholder('同一赛事、荣誉或项目使用相同编号').fill('甲赛')
    await dialog.getByPlaceholder('同一作品跨赛事使用相同编号').fill('甲作品')
    await dialog.getByTestId('review-reason').fill('已按合成材料核定奖级')
    await dialog.getByTestId('review-confirm').click()
    await expect(dialog).not.toBeVisible()
    expect(
      (await request.post(root + '/scores/compute', { headers, data: { class_name: cls } })).ok(),
    ).toBeTruthy()
    await student.goto('/my/scores')
    await pick(student, 'year-select', name)
    await expect(
      student
        .getByText('能力分审核合计', { exact: true })
        .locator('xpath=following-sibling::td[1]'),
    ).toContainText('55.0000')
    await expect(
      student
        .getByText('能力分实际计入', { exact: true })
        .locator('xpath=following-sibling::td[1]'),
    ).toContainText('50.0000')
  } finally {
    await student.close()
  }
})
