import { expect, test } from '@playwright/test'
import { ADMIN, ADMIN_PASSWORD, API } from './constants'
import { apiLogin, csv, documentRules, pick, uiLogin } from './helpers'

test('关账列出缺项，附件 3 引导核定未归班学生，补齐后可关闭学年', async ({ page, request }) => {
  const headers = await apiLogin(request)
  const username = 'TESTCLS01'
  const year = '2085-2086'
  const target = await request.post(`${API}/years`, {
    headers,
    data: { name: year, rule_version_id: await documentRules(request, headers) },
  })
  expect(target.status()).toBe(201)
  const root = `${API}/years/${(await target.json()).id}`
  const account = await request.post(`${API}/users/import`, {
    headers,
    multipart: csv('名册.csv', `学号,姓名,班级,角色\n${username},测试学生,,学生\n`),
  })
  expect((await account.json()).errors).toEqual([])
  const roster: { id: number; username: string; is_active: boolean }[] = await (
    await request.get(`${API}/users?role=student`, { headers })
  ).json()
  const row = roster.find((s) => s.username === username)!
  expect(
    (await request.patch(`${API}/users/${row.id}`, { headers, data: { class_name: '现班' } })).ok(),
  ).toBeTruthy()
  for (const status of ['open', 'reviewing']) {
    expect((await request.patch(`${root}/status`, { headers, data: { status } })).ok()).toBeTruthy()
  }

  await uiLogin(page, ADMIN, ADMIN_PASSWORD)
  await page.goto('/admin')
  const panel = page.getByRole('tabpanel', { name: '学年与规则' })
  const yearRow = panel.getByRole('row').filter({ hasText: year }).first()
  await yearRow.getByRole('button', { name: '设为已结束' }).click()
  const dialog = page.getByRole('dialog', { name: `${year} 学年尚不能关闭` })
  const missing = dialog.getByRole('row').filter({ hasText: username })
  await expect(missing).toContainText('测试学生')
  await expect(missing).toContainText('学年综测归属班级待核定')
  await expect(missing).toContainText('尚未核算')
  await page.keyboard.press('Escape')

  await page.getByRole('tab', { name: '核算与排名' }).click()
  await pick(page, 'year-select', year)
  const scores = page.getByRole('tabpanel', { name: '核算与排名' })
  await scores.getByPlaceholder('班级（留空为全部）').fill('学年原班')
  await scores.getByText('本学年有 1 名学生未归班，核对名单').click()
  await scores
    .getByRole('row')
    .filter({ hasText: username })
    .getByRole('button', { name: '核定班级' })
    .click()
  await expect(panel.getByRole('textbox', { name: '名册账号' })).toHaveValue(username)
  await expect(panel).toContainText('本学年归属班级为 待核定')
  await panel.getByRole('textbox', { name: '核定班级' }).fill('学年原班')
  await panel.getByRole('textbox', { name: '班级核定依据' }).fill('测试学年名册第 2 行')
  await panel.getByRole('button', { name: '保存学年班级' }).click()
  await expect(panel).toContainText('本学年归属班级为 学年原班')
  await page.getByRole('tab', { name: '核算与排名' }).click()
  await expect(scores.getByText(/名学生未归班，核对名单/)).toHaveCount(0)
  expect(await (await request.get(`${root}/unassigned-students`, { headers })).json()).toEqual([])

  const records = roster.filter((s) => s.is_active).map((s) => `${s.username},3,80,75,0`)
  const imported = await request.post(`${root}/college-data/import`, {
    headers,
    multipart: csv(
      '成绩.csv',
      ['学号,学年平均学分绩点,综合素质总分,体测,公益劳动', ...records].join('\n'),
    ),
  })
  expect((await imported.json()).errors).toEqual([])
  expect((await request.post(`${root}/scores/compute`, { headers, data: {} })).ok()).toBeTruthy()
  await page.getByRole('tab', { name: '学年与规则' }).click()
  await yearRow.getByRole('button', { name: '设为已结束' }).click()
  await expect(yearRow).toContainText('已结束')
  await expect(yearRow.getByRole('button', { name: '设为已结束' })).toHaveCount(0)
  await panel.getByRole('button', { name: '查询归属班级' }).click()
  await expect(panel).toContainText('学年已结束。更正会更新历史成绩和导出的班级归属')
  await panel.getByRole('textbox', { name: '核定班级' }).fill('历史核定班')
  await panel.getByRole('textbox', { name: '班级核定依据' }).fill('归档原件')
  await panel.getByRole('button', { name: '保存学年班级' }).click()
  await expect(panel).toContainText('本学年归属班级为 历史核定班')
  const current = await request.get(`${API}/users?class_name=现班`, { headers })
  expect((await current.json()).map((u: { username: string }) => u.username)).toContain(username)
})
