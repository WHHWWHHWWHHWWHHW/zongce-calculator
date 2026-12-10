import { readFileSync } from 'node:fs'

import { expect, test } from '@playwright/test'

import { ADMIN, ADMIN_PASSWORD, API } from './constants'
import { apiLogin, pick, uiLogin } from './helpers'

test('同一组积分按所选学年的规则预估', async ({ request, page }) => {
  const headers = await apiLogin(request)
  const versions = await request.get(`${API}/rules`, { headers })
  const v1 = (await versions.json()).find((r: { rule_id: string }) => r.rule_id === 'ujn-v1')
  const v2 = await request.post(`${API}/rules`, {
    headers,
    data: { content: JSON.parse(readFileSync('../rules/ujn-v2.json', 'utf8')) },
  })
  expect(v2.ok()).toBeTruthy()
  const document = await request.post(`${API}/rules`, {
    headers,
    data: { content: JSON.parse(readFileSync('../rules/ujn-2020-023.json', 'utf8')) },
  })
  expect(document.ok()).toBeTruthy()
  for (const [name, rule_version_id] of [
    ['2000-2001', v1.id],
    ['2001-2002', (await v2.json()).id],
    ['2002-2003', (await document.json()).id],
  ]) {
    const response = await request.post(`${API}/years`, {
      headers,
      data: { name, rule_version_id },
    })
    expect(response.status()).toBe(201)
  }
  await uiLogin(page, ADMIN, ADMIN_PASSWORD)
  await page.goto('/preview')
  await page.getByTestId('pv-second_classroom').fill('9.5')
  await pick(page, 'year-select', '2000-2001')
  await page.getByTestId('pv-submit').click()
  await expect(page.getByTestId('pv-final')).toHaveText('0.0594')
  await pick(page, 'year-select', '2001-2002')
  await expect(page.getByTestId('pv-final')).not.toBeVisible()
  await page.getByTestId('pv-submit').click()
  await expect(page.getByTestId('pv-final')).toHaveText('0.0000')
  await page.getByTestId('pv-second_classroom').fill('10')
  await page.getByTestId('pv-submit').click()
  await expect(page.getByTestId('pv-final')).toHaveText('0.0625')
  await pick(page, 'year-select', '2002-2003')
  await page.getByTestId('pv-second_classroom').fill('9.5')
  await page.getByTestId('pv-morality').fill('8')
  await page.getByTestId('pv-moral-deduction').fill('2.5')
  await page.getByTestId('pv-submit').click()
  await expect(page.getByTestId('pv-final')).toHaveText('0.1281')
})
