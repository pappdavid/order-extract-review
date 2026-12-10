// Run against docs served by python3 -m http.server; requires Playwright + Chromium.
const assert = require('node:assert/strict');
const { chromium } = require('playwright');

(async () => {
  const browser = await chromium.launch({ headless: true });
  try {
    const context = await browser.newContext({ viewport: { width: 1280, height: 1000 } });
    const page = await context.newPage();
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    page.on('console', message => { if (message.type() === 'error') errors.push(message.text()); });
    const response = await page.goto(process.env.DEMO_URL || 'http://localhost:8793/');
    assert.equal(response.status(), 200);
    await page.waitForFunction(() => document.querySelector('#runtime').textContent.includes('● Ready'), null, { timeout: 180000 });
    await page.getByRole('button', { name: /Run pipeline/ }).waitFor({ state: 'visible' });
    const expected = [[1, 0, []], [1, 1, ['delivery_after_order', 'quantity_positive', 'sku_format']],
      [0, 1, ['known_customer', 'total_matches']], [0, 1, ['prompt_injection']]];
    async function run() {
      await page.getByRole('button', { name: /Run pipeline/ }).click();
      await page.waitForFunction(() => document.querySelector('#results').getAttribute('aria-busy') === 'false');
      assert.equal(await page.locator('#run-error').isVisible(), false);
    }
    for (let i = 0; i < expected.length; i++) {
      await page.getByLabel('Sample', { exact: true }).selectOption(String(i));
      await run();
      assert.equal(await page.locator('#accepted-count').textContent(), String(expected[i][0]));
      assert.equal(await page.locator('#review-count').textContent(), String(expected[i][1]));
      const records = JSON.parse(await page.locator('#records').textContent());
      assert.equal(records.length, expected[i][0]);
      for (const rule of expected[i][2]) assert.ok((await page.locator('#exceptions').textContent()).includes(rule));
      const snippets = await page.locator('.issue pre').allTextContents();
      assert.ok(snippets.every(text => text.length > 0));
      if (i === 0) assert.equal(records[0].total, '53.80');
      console.log(`Sample ${i + 1}: ${expected[i][0]} accepted, ${expected[i][1]} review; rules & snippets checked`);
    }
    await page.getByLabel('Sample', { exact: true }).selectOption('0');
    const email = await page.locator('#input').inputValue();
    await page.locator('#input').fill(email.replace('Total: 53.80 EUR', 'Total: 54.80 EUR'));
    await run();
    assert.ok((await page.locator('#exceptions').textContent()).includes('total_matches'));
    assert.equal(await page.locator('#accepted-count').textContent(), '0');
    await page.getByLabel('Input format', { exact: true }).selectOption('xml');
    await page.locator('#input').fill('<PurchaseOrder>');
    await run();
    assert.ok((await page.locator('#exceptions').textContent()).includes('parse_failed'));
    console.log('Edited input changes validation; malformed XML goes to review');
    await context.setOffline(true);
    for (let i = 0; i < 4; i++) {
      await page.getByLabel('Sample', { exact: true }).selectOption(String(i));
      await run();
      assert.equal(await page.locator('#accepted-count').textContent(), String(expected[i][0]));
      assert.equal(await page.locator('#review-count').textContent(), String(expected[i][1]));
    }
    console.log('All four samples rerun offline');
    await page.getByLabel('Sample', { exact: true }).selectOption('1');
    await run();
    await page.screenshot({ path: 'docs/screenshot.png', fullPage: true });
    await page.setViewportSize({ width: 390, height: 844 });
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
    await page.emulateMedia({ colorScheme: 'dark' });
    await page.locator('#records').evaluate(el => { el.scrollTop = 0; });
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    await page.screenshot({ path: process.env.DEMO_MOBILE_SCREENSHOT || 'docs/screenshot-mobile.png', fullPage: true });
    assert.deepEqual(errors, []);
    console.log('Mobile width and dark mode checked; zero console or page errors; screenshot saved');
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
