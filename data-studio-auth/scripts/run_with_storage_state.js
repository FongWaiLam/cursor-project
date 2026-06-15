/**
 * Template: open Looker Studio already authenticated via storageState.
 */
const fs = require("fs");
const path = require("path");
const { launchWithFallback } = require("./browser_config");

const AUTH_STATE_PATH =
  process.env.AUTH_STATE_PATH ||
  path.join("playwright", ".auth", "google_storage_state.json");
const REPORT_URL = process.env.LOOKER_REPORT_URL;

if (!REPORT_URL) {
  console.error("Set LOOKER_REPORT_URL before running.");
  process.exit(1);
}

if (!fs.existsSync(AUTH_STATE_PATH)) {
  console.error(`Missing ${AUTH_STATE_PATH}. Run npm run login first.`);
  process.exit(1);
}

(async () => {
  const browser = await launchWithFallback();
  const context = await browser.newContext({ storageState: AUTH_STATE_PATH });
  const page = await context.newPage();

  await page.goto(REPORT_URL, {
    waitUntil: "domcontentloaded",
    timeout: 120_000,
  });

  console.log("Successfully loaded report with saved session.");
  console.log("Add export/download selectors here, then close the browser.");

  await page.waitForTimeout(5000);
  await browser.close();
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
