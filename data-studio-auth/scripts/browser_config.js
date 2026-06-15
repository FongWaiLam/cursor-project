/**
 * Google blocks Playwright's bundled Chromium ("browser may not be secure").
 * Use installed Chrome/Edge via channel + drop automation flags.
 */
const { chromium } = require("playwright");
const path = require("path");

const CHANNEL = process.env.PLAYWRIGHT_CHANNEL || "chrome";

function launchOptions() {
  return {
    headless: false,
    channel: CHANNEL,
    ignoreDefaultArgs: ["--enable-automation"],
    args: ["--disable-blink-features=AutomationControlled"],
  };
}

async function launchWithFallback() {
  const channels = CHANNEL === "chrome" ? ["chrome", "msedge"] : [CHANNEL];
  let lastErr;
  for (const ch of channels) {
    try {
      return await chromium.launch({ ...launchOptions(), channel: ch });
    } catch (err) {
      lastErr = err;
      console.warn(`Could not launch channel "${ch}": ${err.message}`);
    }
  }
  throw lastErr || new Error("No supported browser channel found");
}

/** Persistent profile — best for one-time Google login. */
async function launchPersistentContext(userDataDir) {
  const channels = CHANNEL === "chrome" ? ["chrome", "msedge"] : [CHANNEL];
  let lastErr;
  for (const ch of channels) {
    try {
      return await chromium.launchPersistentContext(userDataDir, {
        channel: ch,
        headless: false,
        ignoreDefaultArgs: ["--enable-automation"],
        args: ["--disable-blink-features=AutomationControlled"],
        viewport: null,
      });
    } catch (err) {
      lastErr = err;
      console.warn(`Could not launch persistent channel "${ch}": ${err.message}`);
    }
  }
  throw lastErr || new Error("No supported browser channel found");
}

function defaultProfileDir() {
  return path.join("playwright", ".browser-profile");
}

module.exports = {
  launchWithFallback,
  launchPersistentContext,
  defaultProfileDir,
};
