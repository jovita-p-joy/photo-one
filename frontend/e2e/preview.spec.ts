/**
 * The preview viewer on the Check page and the order page, at laptop and phone sizes:
 * open full screen, zoom (wheel / pinch / buttons), switch digital <-> print, close with Esc / X,
 * head-size guides on and off.
 * SCREENSHOT_DIR=<folder> also saves a screenshot of each state (for a visual check).
 */
import {expect, test, type Page} from '@playwright/test';
import {startOrder, waitForCheckPage} from './helpers';

const SHOTS = process.env.SCREENSHOT_DIR;
async function shot(page: Page, name: string) {
  if (SHOTS) await page.screenshot({path: `${SHOTS}/${name}.png`});
}

test('preview viewer: zoom, switch, guides — laptop and phone', async ({page, browser}) => {
  // One photo for both sizes (uploads are rate-limited). The UAE visa has digital + print.
  await page.setViewportSize({width: 1366, height: 768});
  await startOrder(page, /^AE UAE/, /UAE Visa/);
  await page.getByRole('button', {name: 'Start camera'}).click();
  const review = page.getByRole('heading', {name: /^(Looks good|Looks usable|Is your whole face clear)/});
  try {
    await review.waitFor({timeout: 10_000});
  } catch {
    await page.getByRole('button', {name: 'Take photo now'}).click();
    await review.waitFor();
  }
  await page.getByRole('button', {name: 'Use this photo'}).click();
  await waitForCheckPage(page);
  const checkUrl = page.url();
  const orderId = new URL(checkUrl).searchParams.get('order')!;

  // ---- laptop ----
  const thumbs = page.getByRole('button', {name: /preview full screen/});
  await expect(thumbs.first()).toBeVisible();
  const many = (await thumbs.count()) > 1;
  await shot(page, 'laptop-1-check');

  const toggle = page.getByRole('switch', {name: 'Show head-size guides'});
  await toggle.check({force: true}); // the real checkbox is visually hidden behind the switch
  await expect(page.getByTestId('head-guides').first()).toBeVisible();
  await shot(page, 'laptop-2-check-guides');

  await thumbs.first().click();
  const dialog = page.getByRole('dialog');
  await expect(dialog).toBeVisible();
  await expect(dialog.getByTestId('head-guides')).toBeVisible(); // guides follow into the viewer
  const zoomLabel = dialog.getByRole('button', {name: 'Reset zoom'});
  await expect(zoomLabel).toHaveText('100%');
  await shot(page, 'laptop-3-lightbox');

  // wheel zoom toward the cursor
  const box = (await dialog.getByRole('img').boundingBox())!;
  await page.mouse.move(box.x + box.width / 2, box.y + box.height * 0.4);
  await page.mouse.wheel(0, -600);
  await expect(zoomLabel).not.toHaveText('100%');
  // drag to pan
  await page.mouse.down();
  await page.mouse.move(box.x + box.width / 2 + 80, box.y + box.height * 0.4 + 60, {steps: 5});
  await page.mouse.up();
  await shot(page, 'laptop-4-zoomed');

  if (many) {
    const title = await dialog.locator('p').first().textContent();
    await page.keyboard.press('ArrowRight');
    await expect(dialog.locator('p').first()).not.toHaveText(title!);
    await expect(zoomLabel).toHaveText('100%'); // a new photo starts fitted
    await shot(page, 'laptop-5-switched');
  }
  await page.keyboard.press('Escape');
  await expect(dialog).toBeHidden();
  // focus goes back to the thumbnail of the photo last shown (the second one after the switch)
  await expect(thumbs.nth(many ? 1 : 0)).toBeFocused();

  // ---- phone (touch) ----
  const phone = await browser.newContext({
    storageState: await page.context().storageState(), // same guest session
    viewport: {width: 390, height: 844},
    deviceScaleFactor: 2,
    isMobile: true,
    hasTouch: true,
  });
  const p = await phone.newPage();
  await p.goto(checkUrl);
  const pThumbs = p.getByRole('button', {name: /preview full screen/});
  await expect(pThumbs.first()).toBeVisible();
  await shot(p, 'phone-1-check');
  await p.getByRole('switch', {name: 'Show head-size guides'}).check({force: true});
  await p.getByRole('switch', {name: 'Show head-size guides'}).scrollIntoViewIfNeeded();
  await shot(p, 'phone-2-check-guides');

  await pThumbs.first().tap();
  const pDialog = p.getByRole('dialog');
  await expect(pDialog).toBeVisible();
  await shot(p, 'phone-3-lightbox');

  // Two-finger pinch through the DevTools protocol (Playwright has no multi-touch API).
  const pBox = (await pDialog.getByRole('img').boundingBox())!;
  const cx = pBox.x + pBox.width / 2, cy = pBox.y + pBox.height * 0.45;
  const cdp = await phone.newCDPSession(p);
  const touch = (type: string, d: number) =>
    cdp.send('Input.dispatchTouchEvent', {
      type,
      touchPoints: type === 'touchEnd' ? [] : [{x: cx - d, y: cy, id: 1}, {x: cx + d, y: cy, id: 2}],
    });
  await touch('touchStart', 30);
  for (let d = 40; d <= 140; d += 20) await touch('touchMove', d);
  await touch('touchEnd', 0);
  await expect(pDialog.getByRole('button', {name: 'Reset zoom'})).not.toHaveText('100%');
  await shot(p, 'phone-4-pinched');

  if (many) {
    await pDialog.getByRole('button', {name: /^Show /}).last().tap();
    await expect(pDialog.getByRole('button', {name: 'Reset zoom'})).toHaveText('100%');
    await shot(p, 'phone-5-switched');
  }
  await pDialog.getByRole('button', {name: 'Close preview'}).tap();
  await expect(pDialog).toBeHidden();

  // Order page: the same viewer, smaller thumbnails.
  await p.goto(`/orders/${orderId}`);
  const orderThumbs = p.getByRole('button', {name: /preview full screen/});
  await expect(orderThumbs.first()).toBeVisible();
  await orderThumbs.first().scrollIntoViewIfNeeded();
  await shot(p, 'phone-6-order');
  await orderThumbs.first().tap();
  await expect(p.getByRole('dialog')).toBeVisible();
  await shot(p, 'phone-7-order-lightbox');
  await phone.close();

  await page.goto(`/orders/${orderId}`);
  await page.getByRole('button', {name: /preview full screen/}).first().scrollIntoViewIfNeeded();
  await shot(page, 'laptop-6-order');
});
