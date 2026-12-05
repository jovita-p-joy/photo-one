import {expect, type APIRequestContext, type Page} from '@playwright/test';

/** Step 1: pick country + document, enter a guest email, continue to the camera. */
export async function startOrder(page: Page, country: RegExp, doc: RegExp | null) {
  await page.goto('/start.html');
  await page.getByRole('button', {name: country}).click();
  if (doc) await page.getByRole('button', {name: doc}).click();
  await page.getByPlaceholder('you@example.com').fill(`e2e-${Date.now()}@example.com`);
  await page.getByRole('button', {name: 'Continue to camera →'}).click();
  await expect(page).toHaveURL(/\/camera\.html\?.*order=/);
}

/**
 * Admin approval through the API, the way a reviewer's click would do it.
 * The session cookie is Secure; over plain http://localhost a non-browser client won't send it
 * back by itself, so it is copied into the header by hand.
 */
export async function approveAsAdmin(request: APIRequestContext, orderId: string) {
  const login = await request.post('http://localhost:8000/api/auth/login', {
    data: {email: process.env.E2E_ADMIN_EMAIL, password: process.env.E2E_ADMIN_PASSWORD},
  });
  expect(login.ok(), await login.text()).toBeTruthy();
  const cookie = login.headers()['set-cookie'].split(';')[0];
  const r = await request.post(`http://localhost:8000/api/admin/orders/${orderId}/approve`, {data: {note: ''}, headers: {cookie}});
  expect(r.ok(), await r.text()).toBeTruthy();
}
