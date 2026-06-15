/**
 * One-time manual login → save Playwright storageState (cookies + localStorage).
 * Uses installed Chrome/Edge (not bundled Chromium) to pass Google sign-in.
 */
const fs = require("fs");
const path = require("path");
const readline = require("readline");
const {
  launchPersistentContext,
  defaultProfileDir,
} = require("./browser_config");

const AUTH_STATE_PATH =
  process.env.AUTH_STATE_PATH ||
  path.join("playwright", ".auth", "google_storage_state.json");
const REPORT_URL = process.env.LOOKER_REPORT_URL;
const PROFILE_DIR = process.env.BROWSER_PROFILE_DIR || defaultProfileDir();

if (!REPORT_URL) {
  console.error(
    "Set LOOKER_REPORT_URL (e.g. in .env) before running."
  );
  process.exit(1);
}

function waitForEnter() {
  if (!process.stdin.isTTY) {
    console.error(
      "ERROR: npm run login must run in an interactive terminal (Cursor terminal panel)."
    );
    console.error("Background agents cannot press Enter for you after you sign in.");
    process.exit(1);
  }
  return new Promise((resolve) => {
    const rl = readline.createInterface({
      input: process.stdin,
      output: process.stdout,
    });
    rl.question(
      "When the dashboard is fully loaded, press Enter to save the session... ",
      () => {
        rl.close();
        resolve();
      }
    );
  });
}

(async () => {
  fs.mkdirSync(path.dirname(AUTH_STATE_PATH), { recursive: true });
  fs.mkdirSync(PROFILE_DIR, { recursive: true });

  console.log(
    "Launching installed Chrome/Edge (not Playwright Chromium) for Google sign-in."
  );

  const context = await launchPersistentContext(PROFILE_DIR);
  const page = context.pages()[0] || (await context.newPage());

  console.log("Opening Looker Studio — log in manually (Google + 2FA if prompted).");
  console.log(`URL: ${REPORT_URL}`);

  await page.goto(REPORT_URL, {
    waitUntil: "domcontentloaded",
    timeout: 120_000,
  });

  console.log(
    "\nPLEASE LOG IN MANUALLY IN THE BROWSER WINDOW.\n" +
      "Once you see your dashboard fully loaded, return here and press Enter.\n"
  );

  await waitForEnter();

  await context.storageState({ path: AUTH_STATE_PATH });
  if (!fs.existsSync(AUTH_STATE_PATH)) {
    throw new Error(`Failed to write session file at ${AUTH_STATE_PATH}`);
  }
  console.log(`Session saved successfully to ${AUTH_STATE_PATH}`);

  await context.close();
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
