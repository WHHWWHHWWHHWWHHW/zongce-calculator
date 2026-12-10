import { expect, test } from '@playwright/test'
import { ADMIN, ADMIN_PASSWORD, API } from './constants'
import { apiLogin, csv, pick, uiLogin } from './helpers'

test('管理员核定一个学年的归属班级并保留当前账号班级', async ({ page, request }) => {
  const headers = await apiLogin(request)
  const username = 'TESTCLS01'
  const target = await request.post(`${API}/years`, {
    headers,
    data: { name: '2085-2086', rule_version_id: 1 },
  })
  expect(target.status()).toBe(201)
  const yearId = (await target.json()).id
  expect(
    (
      await request.post(`${API}/users/import`, {
        headers,
        multipart: csv('名册.csv', `学号,姓名,班级,角色\n${username},测试学生,现班,学生\n`),
      })
    ).ok(),
  ).toBeTruthy()
  for (const status of ['open', 'reviewing', 'closed']) {
    expect(
      (await request.patch(`${API}/years/${yearId}/status`, { headers, data: { status } })).ok(),
    ).toBeTruthy()
  }
  await uiLogin(page, ADMIN, ADMIN_PASSWORD)
  await page.goto('/admin')
  await page.getByRole('tab', { name: '学年与规则' }).click()
  const panel = page.getByRole('tabpanel', { name: '学年与规则' })
  await pick(page, 'roster-year', '2085-2086')
  await panel.getByRole('textbox', { name: '名册账号' }).fill(username)
  await panel.getByRole('button', { name: '查询归属班级' }).click()
  await expect(panel).toContainText('本学年归属班级为 现班')
  await expect(panel).toContainText('学年已结束。更正会更新历史成绩和导出的班级归属')
  await panel.getByRole('textbox', { name: '核定班级' }).fill('学年原班')
  await panel.getByRole('textbox', { name: '班级核定依据' }).fill('测试学年名册第 2 行')
  await panel.getByRole('button', { name: '保存学年班级' }).click()
  await expect(panel).toContainText('本学年归属班级为 学年原班')
  const stored = await request.get(`${API}/years/${yearId}/classes/${username}`, { headers })
  expect((await stored.json()).class_name).toBe('学年原班')
  const current = await request.get(`${API}/users?class_name=现班`, { headers })
  expect((await current.json()).map((u: { username: string }) => u.username)).toContain(username)
})
