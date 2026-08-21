# Security

## What this app has access to

Claude Usage Bar reads — and, unless read-only mode is on, rewrites — the OAuth
token Claude Code stores in `~/.claude/.credentials.json`. That is the whole
reason the renewal logic is as conservative as it is: Anthropic uses refresh
token rotation, so two programs renewing the same token will invalidate each
other's session. See "Token renewal" in the README.

The app makes network calls to exactly two hosts, both Anthropic's:

- `api.anthropic.com/api/oauth/usage` — read the quota
- `console.anthropic.com/v1/oauth/token` — renew the token

There is no telemetry, no analytics and no third-party endpoint. You can verify
this with `grep -rn "https\?://" src/`.

## Reporting a vulnerability

Open a [security advisory](../../security/advisories/new) rather than a public
issue, especially for anything touching credential handling. Include the version
(`pyproject.toml`), your Windows build, and the relevant part of
`%APPDATA%\ClaudeUsageBar\logs\app.log`.

**Redact your log before attaching it.** It does not log token values, but it
does log file paths and expiry timestamps.

Expect a first reply within a week. This is a hobby project maintained in spare
time; there is no SLA.

## If a renewal goes wrong

The app backs up the credentials file before every rewrite:

```powershell
python run_bar.pyw --restore-creds
```

If that is not enough, `claude login` starts a clean session. Turning on
**read-only mode** in settings stops the app from ever writing to the file
again.
