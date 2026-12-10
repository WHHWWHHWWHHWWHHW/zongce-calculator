import { expect, test } from '@playwright/test'
import { ADMIN, ADMIN_PASSWORD, API } from './constants'
import { apiLogin, csv, uiLogin } from './helpers'

test('班级有缺项时拦截发布，明确补录零分并重算后允许公示', async ({ page, request }) => {
  const headers = await apiLogin(request)
  const cls = '测试核对班'
  const yearName = '2090-2091'
  const yr = await request.post(`${API}/years`, {
    headers,
    data: { name: yearName, rule_version_id: 1 },
  })
  expect(yr.status()).toBe(201)
  const root = `${API}/years/${(await yr.json()).id}`
  expect(
    (
      await request.post(`${API}/users/import`, {
        headers,
        multipart: csv('users.csv', `学号,姓名,班级,角色\nTEST0998,测试核对学生,${cls},学生\n`),
      })
    ).ok(),
  ).toBeTruthy()

  expect(
    (
      await request.post(`${root}/college-data/import`, {
        headers,
        multipart: csv('核定素质.csv', '学号,综合素质总分\nTEST0998,0\n'),
      })
    ).ok(),
  ).toBeTruthy()
  await uiLogin(page, ADMIN, ADMIN_PASSWORD)
  await page.goto('/admin')
  await page.getByRole('tab', { name: '核算与排名' }).click()
  const panel = page.getByRole('tabpanel', { name: '核算与排名' })
  await panel.getByPlaceholder('班级（留空为全部）').fill(cls)
  await panel.getByTestId('year-select').click()
  await page.locator('.el-select-dropdown__item:visible', { hasText: yearName }).click()
  await panel.getByTestId('compute').click()
  await expect(panel.getByTestId('readiness')).toContainText('学年 GPA 缺失')
  await expect(panel.getByTestId('export')).toBeDisabled()
  const publish = () => request.post(`${root}/publications`, { headers, data: { class_name: cls } })
  expect((await publish()).status()).toBe(409)
  await page.getByRole('tab', { name: '成绩表导入' }).click()
  const inputs = page.getByRole('tabpanel', { name: '成绩表导入' })
  await inputs.getByPlaceholder('学生学号').fill('TEST0998')
  await inputs.getByPlaceholder('按原始材料填写，真实零分填 0').fill('0')
  await inputs.getByPlaceholder('填写材料来源或复核结论').fill('测试教务汇总已核实')
  await inputs.getByRole('button', { name: '保存补录' }).click()
  await expect(page.getByText('已保存核定数值，请在核算页重新核算')).toBeVisible()
  await page.getByRole('tab', { name: '核算与排名' }).click()
  expect((await publish()).status()).toBe(409)
  await panel.getByTestId('compute').click()
  await expect(panel.getByTestId('export')).toBeEnabled()
  await expect(panel).toContainText('0.0000')
  expect((await publish()).status()).toBe(201)
})
