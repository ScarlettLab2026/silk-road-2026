const { webkit } = require('playwright');
const path = require('path');
const fs = require('fs');

const HTML = 'file:///Users/scarlett/silk-road/promo/xiaohongshu-ruzhi-cards.html';
const OUT = '/Users/scarlett/silk-road/output/screenshots';

(async () => {
  fs.mkdirSync(OUT, { recursive: true });
  const browser = await webkit.launch();
  const page = await browser.newPage({
    viewport: { width: 1080, height: 1920 },
    deviceScaleFactor: 2,
  });

  await page.goto(HTML, { waitUntil: 'networkidle', timeout: 30000 });
  await page.waitForTimeout(600);

  // hide the floating toolbar so it never lands in a shot
  await page.addStyleTag({ content: '.toolbar { display: none !important; }' });

  const cards = await page.$$('.card');
  console.log(`Found ${cards.length} cards`);

  for (let i = 0; i < cards.length; i++) {
    const name = `ruzhi-${String(i + 1).padStart(2, '0')}.png`;
    try {
      await cards[i].scrollIntoViewIfNeeded();
      await page.waitForTimeout(200);
      await cards[i].screenshot({ path: path.join(OUT, name) });
      console.log(`  OK ${name}`);
    } catch (e) {
      console.log(`  FAIL ${name}: ${e.message?.slice(0, 120)}`);
    }
  }

  await browser.close();
  console.log(`\nDone! ${fs.readdirSync(OUT).length} files in ${OUT}`);
})();
