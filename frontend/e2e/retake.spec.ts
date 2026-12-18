/**
 * A photo that fails: the check page lists what to fix and offers "Retake photo", which opens
 * the camera with the reasons at the top. (The test photo's cream wall fails the US rule of a
 * white background, so the US passport is used here; the upload path is used instead of the camera.)
 */
import {expect, test} from '@playwright/test';
import {startOrder, waitForCheckPage} from './helpers';

test('failing photo ends on the retake screen', async ({page}) => {
  await startOrder(page, /^US USA/, /^US passport/);

  await page.locator('input[type=file]:not([capture])').setInputFiles(process.env.E2E_PHOTO!);
  await page.getByRole('button', {name: 'Use this photo'}).click();

  await waitForCheckPage(page);
  await expect(page.getByText('Needs a new photo')).toBeVisible();
  await expect(page.getByRole('heading', {name: 'What to fix'})).toBeVisible();
  // The retake button is the only way on (no "Continue to payment" for a failed photo).
  await expect(page.getByRole('link', {name: 'Continue to payment →'})).toHaveCount(0);
  await page.getByRole('link', {name: 'Retake photo'}).first().click();

  await expect(page).toHaveURL(/\/camera\.html\?.*retake=1/);
  await expect(page.getByText("Let's fix these in the new photo:")).toBeVisible();
  await expect(page.getByRole('button', {name: 'Start camera'})).toBeVisible();
});
