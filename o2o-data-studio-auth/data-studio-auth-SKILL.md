---
name: data-studio-auth
description: >-
  Authenticate Google Looker Studio (Data Studio) in Playwright via storageState
  cookies. Use from the data-studio-auth project before download/scrape tasks,
  when cookies expire, or when the user mentions auth_generator, google_auth.json,
  or Playwright Data Studio login.
---

# Data Studio auth (storageState)

Project root: `data-studio-auth/` (sibling to `automated-coding` under `cursor-project`).

Reuse a saved browser session (cookies + localStorage) so automation skips Google login. **Never commit** the auth JSON file.

## Paths and env

| Variable | Default | Purpose |
|----------|---------|---------|
| `AUTH_STATE_PATH` | `playwright/.auth/google_storage_state.json` | Saved session file |
| `LOOKER_REPORT_URL` | `.env` / `.env.example` | Report URL after login |
| `PLAYWRIGHT_CHANNEL` | `chrome` | Installed browser (`chrome` or `msedge`) |

## Prerequisites (once per machine)

```bash
cd data-studio-auth
npm install
```

Copy `.env.example` → `.env` and set `LOOKER_REPORT_URL`. Uses **installed Chrome/Edge**, not Playwright Chromium.

## Agent workflow (every Data Studio task)

```
1. npm run check   → exit 0 = OK, exit 1 = expired/missing
2. If not OK → npm run login + user manual sign-in, then re-check
3. npm run open or custom script with storageState
```

**Do not** start download/scrape until `npm run check` exits `0`.

### Step 1 — Validate session

```bash
cd data-studio-auth
npm run check
```

### Step 2 — One-time manual login

Tell the user:

> Chrome/Edge will open. Sign in to Google (2FA if needed), wait until the report dashboard is fully loaded, then press **Enter** in the terminal.

```bash
npm run login
```

Run **in the user's interactive terminal** (not a background agent shell) so Enter can be pressed after sign-in.

### Step 3 — Automation

Extend `scripts/run_with_storage_state.js` or load `storageState` in your own script via `browser_config.js`.

## Daily check

```bash
cd data-studio-auth && npm run check
```

If exit code ≠ `0`, ask the user to run `npm run login` again.

## Troubleshooting

| Symptom | Action |
|---------|--------|
| **"This browser or app may not be secure"** | Scripts use installed Chrome. Install Chrome or `set PLAYWRIGHT_CHANNEL=msedge` |
| Redirect to `accounts.google.com` | Session expired → `npm run login` |
| `SESSION_MISSING` | Run `npm run login` first |

## Scripts

| Script | npm script |
|--------|------------|
| `scripts/auth_generator.js` | `login` |
| `scripts/check_session.js` | `check` |
| `scripts/run_with_storage_state.js` | `open` |
