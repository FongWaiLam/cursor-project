/**
 * Verify saved storageState still logs into Looker Studio.
 * Exit 0 = OK, 1 = missing or expired (re-run auth_generator.js).
 */
const fs = require("fs");
const path = require("path");
const { launchWithFallback } = require("./browser_config");

const AUTH_STATE_PATH =
  process.env.AUTH_STATE_PATH ||
  path.join("playwright", ".auth", "google_storage_state.json");
const REPORT_URL = process.env.LOOKER_REPORT_URL;

const LOGIN_HINTS = [
  "accounts.google.com",
  "ServiceLogin",
  "signin",
  "identifier",
];

function isLoginUrl(url) {
  const lower = url.toLowerCase();
  return LOGIN_HINTS.some((h) => lower.includes(h));
}

(async () => {
  if (!fs.existsSync(AUTH_STATE_PATH)) {
    console.error("SESSION_MISSING");
    console.error(`No auth file at ${AUTH_STATE_PATH}. Run npm run login first.`);
    process.exit(1);
  }

  if (!REPORT_URL) {
    console.error("Set LOOKER_REPORT_URL before checking the session.");
    process.exit(1);
  }

  const browser = await launchWithFallback();
  const context = await browser.newContext({ storageState: AUTH_STATE_PATH });
  const page = await context.newPage();

  try {
    await page.goto(REPORT_URL, {
      waitUntil: "domcontentloaded",
      timeout: 120_000,
    });
    await page.waitForTimeout(3000);

    const url = page.url();
    if (isLoginUrl(url)) {
      console.error("SESSION_EXPIRED");
      console.error(`Redirected to login: ${url}`);
      process.exit(1);
    }

    const signInVisible = await page
      .getByRole("link", { name: /sign in/i })
      .first()
      .isVisible()
      .catch(() => false);

    if (signInVisible) {
      console.error("SESSION_EXPIRED");
      console.error("Sign-in prompt visible on page.");
      process.exit(1);
    }

    console.log("SESSION_OK");
    process.exit(0);
  } finally {
    await browser.close();
  }
})().catch((err) => {
  console.error("SESSION_CHECK_FAILED");
  console.error(err.message);
  process.exit(1);
});
