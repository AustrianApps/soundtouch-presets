#!/usr/bin/env node
/* Retakes the README screenshots (docs/presets.png, picker.png, qr.png, and episodes.png with episodes-choice.png
   when a preset holds a Spotify playlist made of episodes) from a running service:

     node screenshots.mjs http://192.168.1.20:8423

   The page is opened under the README's example address, so that is what the QR code shows. Nothing is played. */
import { chromium } from 'playwright';

const from = (process.argv[2] || '').replace(/\/$/, ''), shown = 'http://192.168.1.10:8423';
if (!from) { console.error('usage: node screenshots.mjs <address of the page>'); process.exit(2); }
const docs = new URL('../docs/', import.meta.url).pathname;
const browser = await chromium.launch();
const context = await browser.newContext({ viewport: { width: 390, height: 620 }, deviceScaleFactor: 2,
  locale: 'en-AT', colorScheme: process.argv[3] || 'dark' });
await context.route(shown + '/**', async route => {
  try { await route.fulfill({ response: await route.fetch({ url: route.request().url().replace(shown, from) }) }); }
  catch { await route.abort(); }
});
const page = await context.newPage();
const settled = async () => {
  await page.waitForLoadState('networkidle').catch(() => {});
  await page.waitForTimeout(1500);
};
await page.goto(shown);
await page.locator('#presets .preset:not(.blank)').first().waitFor();
await settled();
await page.screenshot({ path: docs + 'presets.png' });

await page.locator('#menuButton').click();
await page.locator('#menuQr').click();
await settled();
await page.screenshot({ path: docs + 'qr.png' });
await page.locator('#qrClose').click();

const key = await page.locator('#presets .preset').first().boundingBox();  // held, as on the speaker: changes the station
await page.mouse.move(key.x + key.width / 2, key.y + key.height / 2);
await page.mouse.down();
await page.waitForTimeout(700);
await page.mouse.up();
await page.locator('#cards > *').first().waitFor();
await settled();
await page.screenshot({ path: docs + 'picker.png' });

const folge = await page.evaluate(() => last.presets.findIndex(p => p.folgen));
if (folge >= 0) {
  await page.locator('#close').click();
  await settled();
  const box = await page.locator('#presets .preset').nth(folge).boundingBox();
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await page.mouse.down();
  await page.waitForTimeout(700);
  await page.mouse.up();
  await page.locator('#sUrl').fill(await page.evaluate(i => last.presets[i].name.split(/[-–:|(]/)[0].trim() + ' Hörspiele', folge));
  await page.locator('#cards .tag').first().waitFor();
  await settled();
  await page.screenshot({ path: docs + 'episodes.png' });
  await page.locator('#current button.tag').click();
  await settled();
  await page.screenshot({ path: docs + 'episodes-choice.png' });
}
await browser.close();
