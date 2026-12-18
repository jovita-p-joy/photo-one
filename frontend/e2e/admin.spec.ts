/**
 * The admin panel's main job: a customer pays for a WARN photo (held for review), an admin
 * logs in at /admin, finds the order in the review queue and approves it with the keyboard
 * (A), and the customer's order page turns "Ready to download".
 * The test photo smiles a little, so its verdict is WARN (see happy.spec.ts); it is uploaded
 * through the file input to keep the test short.
 */
import {expect, test} from '@playwright/test';
import {ensureReviewBeforeRelease, startOrder, waitForCheckPage, waitForReady} from './helpers';

test('admin approves a WARN order from the review queue', async ({browser, request}) => {
  await ensureReviewBeforeRelease(request);

  // ---- the customer: photo, payment, order page "Being reviewed"
  const customer = await (await browser.newContext()).newPage();
  await startOrder(customer, /^IN India/, null);
  await customer.locator('input[type=file]:not([capture])').setInputFiles(process.env.E2E_PHOTO!);
  await customer.getByRole('button', {name: 'Use this photo'}).click();
  await waitForCheckPage(customer);
  await expect(customer.getByText('Accepted, with notes')).toBeVisible();
  const orderId = new URL(customer.url()).searchParams.get('order')!;

  await customer.getByRole('link', {name: 'Continue to payment →'}).click();
  await customer.getByRole('button', {name: /^Pay AED/}).click();
  await expect(customer).toHaveURL(/\/mock-pay\//);
  await customer.getByRole('button', {name: 'Pay', exact: true}).click();
  await customer.getByRole('link', {name: 'Back to your order'}).click();
  const status = customer.getByTestId('order-status');
  await expect(status).toHaveText('Being reviewed');

  // ---- the admin: /admin sends a stranger to the login page, then back to the queue
  const admin = await (await browser.newContext()).newPage();
  await admin.goto('/admin#/review');
  await expect(admin).toHaveURL(/\/login\?next=/);
  await admin.getByLabel('Email').fill(process.env.E2E_ADMIN_EMAIL!);
  await admin.getByLabel('Password').fill(process.env.E2E_ADMIN_PASSWORD!);
  await admin.getByRole('button', {name: 'Log in'}).click();
  await expect(admin).toHaveURL(/\/admin#\/review$/);
  await expect(admin.getByRole('heading', {name: /Review queue/})).toBeVisible();

  // Older orders may be waiting too: move with J until our card is the current one.
  const card = admin.locator(`[data-testid="review-card"][data-order-id="${orderId}"]`);
  await expect(card).toBeVisible();
  for (let i = 0; i < 50 && (await card.getAttribute('data-current')) === null; i++) await admin.keyboard.press('j');
  await expect(card).toHaveAttribute('data-current', 'true');
  // the reviewer sees the unwatermarked final and the checks before deciding
  await expect(card.getByRole('img', {name: /^Final/}).first()).toBeVisible();
  await expect(card.getByRole('cell', {name: 'warn', exact: true}).first()).toBeVisible();

  await admin.keyboard.press('a');
  await expect(card).toHaveCount(0); // decided: it leaves the queue
  await expect(admin.getByRole('status').filter({hasText: 'approved'})).toBeVisible();

  // ---- the customer: "Preparing your final photo" while the worker makes the final files, then ready
  await customer.reload();
  await waitForReady(customer);
});
