/**
 * The whole journey with a photo that is accepted:
 * start -> camera (fake webcam) -> check -> pay (mock page) -> order page -> download.
 * The test photo smiles a little, so its verdict is WARN: after payment it waits for a
 * reviewer, which the test plays through the admin API.
 */
import {statSync} from 'node:fs';
import {expect, test} from '@playwright/test';
import {approveAsAdmin, startOrder, waitForCheckPage, waitForReady} from './helpers';

test('start → camera → check → pay → download', async ({page, request}) => {
  await startOrder(page, /^IN India/, null); // one document: the Indian passport

  // Camera: the live guide takes the photo by itself when the face is right; otherwise the shutter.
  await page.getByRole('button', {name: 'Start camera'}).click();
  const review = page.getByRole('heading', {name: /^(Looks good|Looks usable|Is your whole face clear)/});
  try {
    await review.waitFor({timeout: 10_000});
  } catch {
    await page.getByRole('button', {name: 'Take photo now'}).click();
    await review.waitFor();
  }
  await page.getByRole('button', {name: 'Use this photo'}).click();

  // Check page: accepted, with the watermarked preview(s).
  await waitForCheckPage(page);
  await expect(page.getByText(/Accepted, with notes|Passed all checks/)).toBeVisible();
  await expect(page.getByRole('img', {name: /Preview/}).first()).toBeVisible();
  const orderId = new URL(page.url()).searchParams.get('order')!;

  // Pay: our page, then the mock provider's page, then back to the order.
  await page.getByRole('link', {name: 'Continue to payment →'}).click();
  await page.getByRole('button', {name: /^Pay AED/}).click();
  await expect(page).toHaveURL(/\/mock-pay\//);
  await page.getByRole('button', {name: 'Pay', exact: true}).click();
  await page.getByRole('link', {name: 'Back to your order'}).click();
  await expect(page).toHaveURL(new RegExp(`/orders/${orderId}$`));

  // WARN photo: reviewed before release. (A PASS photo goes straight to "Preparing your final photo".)
  const status = page.getByTestId('order-status');
  await expect(status).toHaveText(/Being reviewed|Preparing your final photo|Ready to download/);
  if (/Being reviewed/.test((await status.textContent()) ?? '')) {
    await approveAsAdmin(request, orderId);
    await page.reload();
  }
  await waitForReady(page); // the final files are made after approval

  // Download every final file.
  const buttons = page.getByRole('button', {name: /^Download/});
  await expect(buttons.first()).toBeVisible();
  for (let i = 0; i < (await buttons.count()); i++) {
    const [download] = await Promise.all([page.waitForEvent('download'), buttons.nth(i).click()]);
    expect(statSync(await download.path()).size).toBeGreaterThan(10_000);
  }
});
