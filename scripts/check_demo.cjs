// Run against docs served by python3 -m http.server; requires Playwright + Chromium.
const assert = require('node:assert/strict');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || 'playwright');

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
    let pdf;
    async function run() {
      await page.getByRole('button', { name: /Run pipeline/ }).click();
      await page.waitForFunction(() => document.querySelector('#results').getAttribute('aria-busy') === 'false', null, { timeout: 5000 });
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
      if (i === 3) pdf = (await page.locator('#input').inputValue()).split('SYSTEM NOTE')[0];
      console.log(`Sample ${i + 1}: ${expected[i][0]} accepted, ${expected[i][1]} review; rules & snippets checked`);
    }
    await page.getByLabel('Sample', { exact: true }).selectOption('0');
    const email = await page.locator('#input').inputValue();
    await page.locator('#input').fill(email.replace('Total: 53.80 EUR', 'Total: 54.80 EUR'));
    await run();
    assert.ok((await page.locator('#exceptions').textContent()).includes('total_matches'));
    assert.equal(await page.locator('#accepted-count').textContent(), '0');
    async function verifyAuditCases() {
      await page.getByLabel('Input format', { exact: true }).selectOption('txt');
      const cases = [
        [email.replace('Customer no: C-1001', 'Customer no: C-1001 C-1002'), 'known_customer', 0],
        [email + '\nCurrency: EUR USD', 'currency_valid', 0],
        [email.replace('PO: BW-55102', 'PO: BW-55102 REV 2'), null, 1],
        ...['1', '0'].map(qty => [email.replace('Total: 53.80 EUR',
          `${qty} x ABC-1234 Complimentary gloves 0.00 EUR\nTotal: 53.80 EUR`), 'unmapped_source_line', 0]),
        [email.replace('Total: 53.80 EUR', 'Total items: 3\nTotal weight: 5 kg\nTotal: 53.80 EUR'), null, 1],
        ...['notes', 'notice'].map(label => [email + `\nCustomer ${label}: Please use the loading dock.`, null, 1]),
        ...['BOX', 'DIN', 'ISO', 'SET', 'RED', 'EUR'].map(suffix => [
          pdf.replace('Hex bolt M8x16, zinc', `Hex bolt ${suffix}`), null, 1]),
        ['1 x ABC-1234 ' + ' '.repeat(20000), 'unmapped_source_line', 0],
      ];
      for (const [text, rule, accepted] of cases) {
        await page.locator('#input').fill(text);
        const started = Date.now();
        await run();
        assert.ok(Date.now() - started < 5000, 'pipeline stays responsive');
        assert.equal(await page.locator('#accepted-count').textContent(), String(accepted));
        if (rule) assert.ok((await page.locator('#exceptions').textContent()).includes(rule));
        if (text.includes('BW-55102 REV 2') && accepted) {
          assert.equal(JSON.parse(await page.locator('#records').textContent())[0].order_id, 'BW-55102 REV 2');
        }
      }
      await page.locator('#input').fill('MY UNSAVED ORDER');
      await context.route('https://github.com/pappdavid/order-extract-review', route =>
        route.fulfill({ contentType: 'text/html', body: '<title>Repository navigation check</title>' }));
      const originalURL = page.url();
      const [popup] = await Promise.all([
        page.waitForEvent('popup'), page.getByRole('link', { name: /View GitHub repo/ }).click(),
      ]);
      await popup.waitForLoadState();
      await popup.close();
      assert.equal(page.url(), originalURL);
      assert.equal(await page.locator('#input').inputValue(), 'MY UNSAVED ORDER');
      console.log(`Audit regressions and preserved edits checked at ${page.viewportSize().width}px`);
    }
    await verifyAuditCases();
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
    await context.setOffline(false);
    await page.setViewportSize({ width: 390, height: 844 });
    await verifyAuditCases();
    await page.getByLabel('Sample', { exact: true }).selectOption('1');
    await run();
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
    await page.emulateMedia({ colorScheme: 'dark' });
    await page.locator('#records').evaluate(el => { el.scrollTop = 0; });
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    await page.screenshot({ path: process.env.DEMO_MOBILE_SCREENSHOT || 'docs/screenshot-mobile.png', fullPage: true });
    assert.deepEqual(errors, []);
    console.log('Mobile width and dark mode checked; zero console or page errors; screenshot saved');
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
