import { readFileSync } from 'node:fs'
import { expect, test } from '@playwright/test'

import { ADMIN, ADMIN_PASSWORD, API } from './constants'
import { apiLogin, csv, uiLogin } from './helpers'

test('在附件一台账录入三查和处分，重算后按原件导出附件三', async ({ page, request }) => {
  const headers = await apiLogin(request)
  const rule = JSON.parse(readFileSync('../rules/ujn-2020-023.json', 'utf8'))
  const version = await request.post(`${API}/rules`, { headers, data: { content: rule } })
  expect(version.ok()).toBeTruthy()
  const cls = '测试台账班'
  const username = 'TEST0997'
  const yearName = '2024-2025'
  const res = await request.post(`${API}/years`, {
    headers,
    data: { name: yearName, rule_version_id: (await version.json()).id },
  })
  expect(res.ok()).toBeTruthy()
  const root = `${API}/years/${(await res.json()).id}`
  expect(
    (
      await request.post(`${API}/users/import`, {
        headers,
        multipart: csv('users.csv', `学号,姓名,班级,角色\n${username},测试台账学生,${cls},学生`),
      })
    ).ok(),
  ).toBeTruthy()
  expect(
    (
      await request.post(`${root}/college-data/import`, {
        headers,
        multipart: csv(
          '合成.csv',
          `学号,学年平均学分绩点,政治素养,品德修养,纪律观念,诚信评价,第二课堂,公益劳动,体测,宿舍检查\n${username},3.6,8,8,5,4,9.5,12,60,59.99`,
        ),
      })
    ).ok(),
  ).toBeTruthy()
  await uiLogin(page, ADMIN, ADMIN_PASSWORD)
  await page.goto('/admin')
  await page.getByRole('tab', { name: '成绩表导入' }).click()
  const inputs = page.getByRole('tabpanel', { name: '成绩表导入' })
  await inputs.getByTestId('year-select').click()
  await page.locator('.el-select-dropdown__item:visible', { hasText: yearName }).click()
  const editor = inputs
    .locator('section')
    .filter({ has: page.getByRole('button', { name: '读取台账' }) })
    .last()
  await editor.getByPlaceholder('学生学号').fill(username)
  await editor.getByRole('button', { name: '读取台账' }).click()
  for (const label of ['学院三查通报', '校级警告']) {
    await editor.getByRole('button', { name: '增加事项' }).click()
    const entry = editor.locator('fieldset').last()
    await entry.getByPlaceholder('事项编号').fill('TEST-001')
    await entry.locator('.el-select').click()
    const listId = await entry.getByRole('combobox').getAttribute('aria-controls')
    await page.locator(`[id="${listId}"]`).getByRole('option', { name: label, exact: true }).click()
    await entry.getByPlaceholder('通报文号或材料出处').fill('合成通报')
    if (label === '学院三查通报') await entry.getByPlaceholder('通报核定分值').fill('8')
  }
  await editor.getByPlaceholder('本次核定或更正依据').fill('已复核合成原件')
  await editor.getByRole('button', { name: '保存台账' }).click()
  await expect(page.getByText('附减分台账已保存，请重新核算')).toBeVisible()
  await page.getByRole('tab', { name: '核算与排名' }).click()
  const panel = page.getByRole('tabpanel', { name: '核算与排名' })
  await panel.getByPlaceholder('班级（留空为全部）').fill(cls)
  await panel.getByTestId('compute').click()
  await expect(panel.getByTestId('export')).toBeEnabled()
  await expect(panel).toContainText('3.1344')
  if (process.env.ZONGCE_TEST_SCHOOL_TEMPLATE) {
    await panel.getByLabel('学校空白模板').setInputFiles(process.env.ZONGCE_TEST_SCHOOL_TEMPLATE)
    await panel.getByLabel('核定体测等级表').setInputFiles({
      name: '合成.csv',
      mimeType: 'text/csv',
      buffer: Buffer.from(`学号,体质测试总评等级\n${username},及格`),
    })
    const download = page.waitForEvent('download')
    await panel.getByRole('button', { name: '导出附件 3（.xls）' }).click()
    expect((await download).suggestedFilename()).toBe(`${yearName}-${cls}-附件3.xls`)
  }
})
