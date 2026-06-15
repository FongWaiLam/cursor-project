# data-studio-auth

Save a Google / Looker Studio session with Playwright `storageState`, then reuse it for automation without logging in each run.

## Setup

```powershell
cd data-studio-auth
npm install
```

Copy `.env.example` to `.env` and set `LOOKER_REPORT_URL`.

## Commands

| Command | Purpose |
|---------|---------|
| `npm run login` | One-time manual login (installed Chrome/Edge) |
| `npm run check` | Verify session not expired |
| `npm run open` | Open report with saved session |

Load env on Windows:

```powershell
Get-Content .env | ForEach-Object {
  if ($_ -match '^\s*([^#=]+)=(.*)$') { Set-Item -Path "env:$($matches[1].Trim())" -Value $matches[2].Trim() }
}
npm run login
```

Agent skill: `.cursor/skills/data-studio-auth/SKILL.md`
