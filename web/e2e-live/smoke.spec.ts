import { expect, test } from '@playwright/test';

// A smoke test of the live site: the page, the data it reads and the headers it is served with.
// It checks that things work, not that every layer looks right (the other suites do that).
//
//   SITE_URL        the deployed site (required)
//   MAX_AGE_DAYS    the newest date may be at most this many days old (default 14; ERA5 lags ~6)
//   MIN_DATES       at least this many published dates (default 1)
const MAX_AGE_DAYS = Number(process.env.MAX_AGE_DAYS ?? 14);
const MIN_DATES = Number(process.env.MIN_DATES ?? 1);

interface ManifestShape {
  dates: string[];
  built_layers: string[];
  built_at: string;
  points?: unknown;
}

test('the site loads its data and draws a map', async ({ page }) => {
  const errors: string[] = [];
  const failed: string[] = [];
  page.on('pageerror', (e) => errors.push(e.message));
  page.on('response', (r) => r.status() >= 400 && failed.push(`${r.status()} ${r.url()}`));
  const manifestResponse = page.waitForResponse((r) => /manifest\.json/.test(r.url()));
  // A fixed view of the open South Atlantic, where every deployment has point data.
  // Today mode: the front end opens in the Climate view (Year frame) by default, which has no date.
  await page.goto('./?mode=today&center=0.25,-35.25&zoom=4&particles=off');
  const res = await manifestResponse;
  expect(res.status()).toBe(200);
  await expect(page.locator('body')).toHaveAttribute('data-ready', 'true', { timeout: 60_000 });

  // The data is fresh and complete enough.
  const m = (await res.json()) as ManifestShape;
  expect(m.dates.length, 'published dates').toBeGreaterThanOrEqual(MIN_DATES);
  const newest = m.dates.at(-1)!;
  const age = (Date.now() - Date.parse(`${newest}T00:00:00Z`)) / 86_400_000;
  expect(age, `the newest date, ${newest}, is ${age.toFixed(1)} days old`).toBeLessThanOrEqual(MAX_AGE_DAYS);
  expect(m.built_layers.length).toBeGreaterThan(0);
  await expect(page.locator('body')).toHaveAttribute('data-date', newest);

  // The page shows what it should: the legend, the credit, the time bar on the newest date.
  await expect(page.locator('.legend-title')).not.toBeEmpty();
  await expect(page.locator('#credits')).toContainText('Copernicus Climate Change Service');
  await expect(page.locator('.tb-date')).toHaveText(newest);

  // The map really drew the data: the middle of the screen is not the background colour.
  const box = (await page.locator('#map canvas').boundingBox())!;
  const shot = await page.screenshot({ clip: { x: Math.round(box.x + box.width / 2), y: Math.round(box.y + box.height / 2), width: 1, height: 1 } });
  const { decodePng } = await import('../src/png');
  const px = (await decodePng(shot)).data;
  expect([px[0], px[1], px[2]]).not.toEqual([11, 14, 20]);

  // Point and series chunks are reachable (this fails if the bucket's CORS is wrong).
  if (m.points) {
    await page.mouse.click(Math.round(box.x + box.width / 2), Math.round(box.y + box.height / 2));
    await expect(page.locator('#readout')).toBeVisible();
    await expect(page.locator('body')).toHaveAttribute('data-readout', /.+/, { timeout: 30_000 });
    await expect(page.locator('body')).toHaveAttribute('data-chart', /:\d+/, { timeout: 30_000 });
  }
  expect(failed, 'requests that failed').toEqual([]);
  expect(errors, 'page errors').toEqual([]);
});

test('the site opens in the Climate view with the annual mean, its zonal budget and no failed requests', async ({ page }) => {
  const failed: string[] = [];
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(e.message));
  page.on('response', (r) => r.status() >= 400 && failed.push(`${r.status()} ${r.url()}`));
  const zonal = page.waitForResponse((r) => /clim\/zonal\/year\.json/.test(r.url()));
  const manifestResponse = page.waitForResponse((r) => /manifest\.json/.test(r.url()));
  await page.goto('./?overview=0&particles=off');
  await expect(page.locator('body')).toHaveAttribute('data-ready', 'true', { timeout: 60_000 });
  await expect(page.locator('body')).toHaveAttribute('data-mode', 'climate');
  await expect(page.locator('.tb-date')).toHaveText('Annual mean');
  expect((await zonal).status()).toBe(200); // the strip and the overview read the Year frame's budget
  // Every item of the strip has a value. The one exception is "Biosphere power", which is a dash
  // until the biosphere's Climate frames are published (the manifest's clim.bio): from then on a
  // dash there means the pipeline left its numbers out of the Year frame's zonal file.
  const manifest = (await (await manifestResponse).json()) as { clim?: { bio?: unknown } | null };
  const biosphereFrames = !!manifest.clim?.bio;
  const items = page.locator('#strip .es-item');
  await expect(items).not.toHaveCount(0);
  await expect
    .poll(
      () =>
        items.evaluateAll(
          (els, withBio) =>
            els
              .filter((e) => withBio || (e as HTMLElement).dataset.id !== 'bio')
              .map((e) => ({ id: (e as HTMLElement).dataset.id, text: e.textContent ?? '' }))
              .filter((e) => e.text.includes('—'))
              .map((e) => e.id),
          biosphereFrames,
        ),
      { timeout: 30_000, message: 'strip items still showing a dash' },
    )
    .toEqual([]);
  expect(failed, 'requests that failed').toEqual([]);
  expect(errors, 'page errors').toEqual([]);
});

test('the manifest is never cached for long, so a new day shows up', async ({ page }) => {
  const manifestResponse = page.waitForResponse((r) => /manifest\.json/.test(r.url()));
  await page.goto('./');
  const cache = (await (await manifestResponse).allHeaders())['cache-control'] ?? '';
  const maxAge = /max-age=(\d+)/.exec(cache)?.[1];
  const ok = /no-cache|no-store/.test(cache) || (maxAge !== undefined && Number(maxAge) <= 300);
  expect(ok, `manifest.json is served with cache-control "${cache}"`).toBe(true);
});
