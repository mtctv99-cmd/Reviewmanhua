import { test } from '@playwright/test';

test('diagnose blank screen', async ({ page }) => {
  page.on('console', msg => console.log('PAGE CONSOLE:', msg.type(), msg.text()));
  page.on('pageerror', err => console.log('PAGE ERROR:', err.stack || err.message));
  await page.goto('http://localhost:4321/');
  await page.waitForTimeout(2000);
});
