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
 * After "Use this photo": wait for the check page. If the API refuses the upload because of its
 * rate limit (10 uploads per 10 minutes per IP), stop at once with a clear reason instead of
 * waiting for the timeout.
 */
export async function waitForCheckPage(page: Page) {
  // The watcher never rejects (it would be an unhandled error once the page closes).
  const limited = page
    .getByText('Too many requests')
    .waitFor({timeout: 150_000})
    .then(() => 'limited' as const, () => 'gone' as const);
  const arrived = page.waitForURL(/\/check\.html/, {timeout: 150_000}).then(() => 'ok' as const);
  if ((await Promise.race([arrived, limited])) === 'limited') {
    throw new Error('The API refused the upload: too many uploads from this computer in 10 minutes (rate limit). Wait 10 minutes or restart the API, then run again.');
  }
}

/**
 * An admin session for API calls: logs in and returns the cookie header.
 * The session cookie is Secure; over plain http://localhost a non-browser client won't send it
 * back by itself, so it is copied into the header by hand.
 */
export async function adminCookie(request: APIRequestContext): Promise<string> {
  const login = await request.post('http://localhost:8000/api/auth/login', {
    data: {email: process.env.E2E_ADMIN_EMAIL, password: process.env.E2E_ADMIN_PASSWORD},
  });
  expect(login.ok(), await login.text()).toBeTruthy();
  return login.headers()['set-cookie'].split(';')[0];
}

/** Admin approval through the API, the way a reviewer's click would do it. */
export async function approveAsAdmin(request: APIRequestContext, orderId: string) {
  const cookie = await adminCookie(request);
  const r = await request.post(`http://localhost:8000/api/admin/orders/${orderId}/approve`, {data: {note: ''}, headers: {cookie}});
  expect(r.ok(), await r.text()).toBeTruthy();
}

/** Make sure paid WARN photos wait for a reviewer (someone may have switched it off in Settings). */
export async function ensureReviewBeforeRelease(request: APIRequestContext) {
  const cookie = await adminCookie(request);
  const r = await request.put('http://localhost:8000/api/admin/settings/review_warn_before_release', {data: {value: true}, headers: {cookie}});
  expect(r.ok(), await r.text()).toBeTruthy();
}
