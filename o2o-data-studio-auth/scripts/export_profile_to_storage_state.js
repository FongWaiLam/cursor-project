/**
 * Export cookies from existing .browser-profile → storageState JSON
 * (use when you logged in but never pressed Enter during npm run login)
 */
const fs = require("fs");
const path = require("path");
const {
  launchPersistentContext,
  defaultProfileDir,
} = require("./browser_config");

const AUTH_STATE_PATH =
  process.env.AUTH_STATE_PATH ||
  path.join("playwright", ".auth", "google_storage_state.json");
const PROFILE_DIR = process.env.BROWSER_PROFILE_DIR || defaultProfileDir();

(async () => {
  if (!fs.existsSync(PROFILE_DIR)) {
    console.error(`No browser profile at ${PROFILE_DIR}`);
    process.exit(1);
  }
  fs.mkdirSync(path.dirname(AUTH_STATE_PATH), { recursive: true });

  const context = await launchPersistentContext(PROFILE_DIR);
  await context.storageState({ path: AUTH_STATE_PATH });
  await context.close();

  if (!fs.existsSync(AUTH_STATE_PATH)) {
    throw new Error("Export failed");
  }
  console.log(`Exported session to ${AUTH_STATE_PATH}`);
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
