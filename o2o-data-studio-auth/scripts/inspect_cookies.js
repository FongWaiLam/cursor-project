/**
 * Summarize cookie expiry from storageState (no cookie values printed).
 */
const fs = require("fs");
const path = require("path");

const AUTH_STATE_PATH =
  process.env.AUTH_STATE_PATH ||
  path.join("playwright", ".auth", "google_storage_state.json");

if (!fs.existsSync(AUTH_STATE_PATH)) {
  console.error(`No session file at ${AUTH_STATE_PATH}`);
  console.error("Run npm run login first (interactive terminal).");
  process.exit(1);
}

const state = JSON.parse(fs.readFileSync(AUTH_STATE_PATH, "utf8"));
const cookies = state.cookies || [];

if (cookies.length === 0) {
  console.log("No cookies in storage state.");
  process.exit(0);
}

const now = Date.now() / 1000;
const rows = cookies.map((c) => {
  const exp = c.expires;
  const isSession = exp === -1 || exp === undefined;
  const expired = !isSession && exp < now;
  const expiresAt = isSession
    ? "session (browser session — may still work when restored)"
    : new Date(exp * 1000).toISOString();
  const daysLeft =
    isSession || expired
      ? null
      : ((exp - now) / 86400).toFixed(1);
  return {
    name: c.name,
    domain: c.domain,
    expiresAt,
    daysLeft: daysLeft != null ? `${daysLeft}d` : expired ? "EXPIRED" : "—",
  };
});

rows.sort((a, b) => {
  if (a.expiresAt === b.expiresAt) return 0;
  if (a.expiresAt.includes("session")) return 1;
  if (b.expiresAt.includes("session")) return -1;
  return a.expiresAt.localeCompare(b.expiresAt);
});

console.log(`File: ${AUTH_STATE_PATH}`);
console.log(`Cookies: ${cookies.length}\n`);
console.log("name | domain | expires (UTC) | status");
console.log("-".repeat(72));
for (const r of rows) {
  console.log(`${r.name} | ${r.domain} | ${r.expiresAt} | ${r.daysLeft}`);
}

const dated = cookies.filter((c) => c.expires > 0);
if (dated.length) {
  const earliest = Math.min(...dated.map((c) => c.expires));
  const latest = Math.max(...dated.map((c) => c.expires));
  console.log("\nEarliest hard expiry:", new Date(earliest * 1000).toISOString());
  console.log("Latest hard expiry: ", new Date(latest * 1000).toISOString());
  console.log(
    "\nNote: Google may still require re-login before cookie expiry (idle, policy, 2FA)."
  );
}
