# Claude Usage Bar

A tray app that shows your Claude usage quota live, inside the Windows 11
taskbar. Thick **5-hour session** bar, thin **weekly limit** stripe above it.

![The bar sitting in the Windows 11 taskbar](docs/bar.png)

There is no supported API for putting a widget in the Windows 11 taskbar —
deskbands were removed. This does it with a raw `WS_EX_LAYERED` child window of
`Shell_TrayWnd` that Qt paints into. [Why that shape, and what else was
tried](#embedding-in-the-taskbar-three-measured-approaches).

## What it does

- **Does not guess** the quota — reads the real percentage from Anthropic's own endpoint
- **No setup** if you are signed in to Claude Code on this PC; it finds the token itself
- Starts at logon, sits in the background, no admin rights needed
- Right-click: minimise to tray, refresh, pick the account to show, settings, quit
- Hover: exact percentages and reset countdowns
- Click: detail panel, including the per-model breakdown and an **All accounts** button
- **Several Claude accounts**: every account you `claude /login` with is
  remembered; see them side by side and switch Claude Code between them
  ([Multiple accounts](#multiple-accounts))
- Start Menu and desktop shortcuts, so it is in the Windows app list
- Threshold notifications, **off by default**
- English and Turkish, switchable in settings

## Requirements

- Windows 11 (tested on 26200; the taskbar geometry is Windows 11 specific)
- Claude Code signed in on the same machine, or the token in Windows Credential Manager
- Python 3.11+ only if you run from source — the built exe bundles its own

## Install

### Download

Grab the latest zip from [Releases](../../releases), unzip it anywhere and run
`ClaudeUsageBar.exe`. Nothing to install, no admin rights.

**Windows will warn you about an unknown publisher.** The exe is unsigned — this
is a hobby project and a code-signing certificate costs more per year than the
project is worth. Rather than asking you to click through the warning on faith,
every release is built by a [public workflow](.github/workflows/release.yml)
straight from its tag, and ships with the SHA-256 of the archive. Check it:

```powershell
Get-FileHash .\ClaudeUsageBar-v1.1.0-win64.zip -Algorithm SHA256
```

If that hash does not match the one in the release notes, do not run it.

### Build it yourself

```powershell
# Build and install to %LOCALAPPDATA%, with a logon entry
powershell -ExecutionPolicy Bypass -File build.ps1
powershell -ExecutionPolicy Bypass -File install.ps1

# Or run from source, no build
pip install PySide6
python run_bar.pyw
```

The downloaded zip runs from wherever you unzip it and does not start at logon.
`install.ps1` copies the built app to `%LOCALAPPDATA%\Programs\ClaudeUsageBar`,
points the logon entry there, and adds **Start Menu** and **desktop** shortcuts
(the Start Menu one is what puts it in Windows' app list and search), so moving
the project folder later does not break the install. Built size: **~118 MB on disk**, **~52 MB private working
set** while running (Task Manager shows ~210 MB; the difference is shared Qt
libraries).

Uninstall: `powershell -ExecutionPolicy Bypass -File uninstall.ps1` removes the
app, the logon entry and both shortcuts (`-Purge` also deletes settings, logs
and saved accounts).

### Or don't install it yourself

Paste this repo's URL into a Claude Code session you trust and ask it to set the
bar up. Everything it needs is right here: two PowerShell scripts, no admin
rights, and a `--diagnose` flag so it can check its own work. Fitting, for a tool
whose entire job is telling you how much Claude you have left. 🙂

It will need your OK for two things — downloading PySide6 and PyInstaller, and
writing the logon entry — so read [Privacy and credentials](#privacy-and-credentials)
before you let any agent install anything that touches your tokens.

## Settings

Right-click the bar or the tray icon → **Settings**. Everything also lives in
`%APPDATA%\ClaudeUsageBar\config.json`.

| Setting | Values | Default |
|---|---|---|
| `language` | `en`, `tr` | `en` |
| `background_style` | `panel`, `auto`, `sunken`, `#RRGGBB` | `panel` |
| `embed_mode` | `embedded`, `floating` | `embedded` |
| `theme` | `semantic`, `claude` | `semantic` |
| `bar_width` / `bar_height` / `margin` | pixels | 240 / 48 / 12 |
| `poll_interval_sec` | 15–600 | 60 |
| `notify_enabled` / `notify_thresholds` | bool / percent list | off / 80, 95 |
| `read_only_credentials` | bool | off |
| `display_account` | saved account id, or `""` to follow Claude Code | `""` |

**Bar background.** `panel` draws a rounded chip behind the bars, sized from the
canvas edges so it fills the taskbar's height rather than floating in the middle
of it. `auto` draws nothing and leaves the bars flush with the taskbar. Chip
styles pull their content in by `CONTAINER_PAD_X`; without that the corner
radius clips the weekly percentage.

**Language.** English is the source language and the default; Turkish is a
catalogue on top of it in [`i18n.py`](src/claude_usage_bar/i18n.py). Log files
stay English whatever the setting says — they are read by whoever is debugging,
not by whoever is using the bar. Adding a language is one dict; see
[Contributing](#contributing).

## Multiple accounts

**Adding one.** Sign in from a terminal with `claude /login`. The bar notices
the new session in `.credentials.json`, asks Anthropic whose it is, and saves a
copy under `%APPDATA%\ClaudeUsageBar\accounts\`. Do it once per account; the
next `/login` replaces Claude Code's session, but the bar keeps the earlier one.

**Seeing them.** Click the bar → **All accounts**, or right-click →
**Account → Accounts…**. Every saved account gets a row with its plan, 5-hour
and weekly usage and reset times. Two badges show which account Claude Code is
signed in with (*Active in Claude Code*) and which one the bar shows (*On the
bar*). Usage is fetched when the window opens and on **Refresh now**, not
continuously, to stay clear of the endpoint's rate limit.

**Showing one on the bar.** **Show on bar** in the window, or right-click →
**Account**. *Active account (Claude Code)* follows whatever Claude Code is
signed in with; picking a specific account pins it.

**Switching Claude Code.** **Make active** writes that account's session into
`.credentials.json`, after saving the outgoing account's newest tokens and
backing the file up; `mcpOAuth` and every other key are left alone. Claude
Code sessions already open in a terminal keep the old account until they
restart, so if any are running you choose:

| Choice | What happens |
|---|---|
| Switch now | Switches; the open sessions carry on with the old account |
| Close sessions and switch | Force-closes terminal `claude.exe` processes, then switches |
| Switch when they end | Checks every 5 s and switches once none are left (can be cancelled) |
| Cancel | Nothing changes |

Only terminal sessions count. The Claude desktop app, and the Claude Code it
runs for its own sessions, sign in on their own and are never closed. A pending
switch is forgotten if the bar restarts.

**Who renews which token.** The active account's saved copy is only a mirror:
its live token is the one in `.credentials.json`, and renewing it through the
copy as well would rotate the refresh token out from under Claude Code. Every
other account exists only in its copy, so the bar is its sole owner and renews
it itself.

## Troubleshooting

```powershell
python run_bar.pyw --diagnose        # taskbar, credentials, usage data
python run_bar.pyw --console --debug
```

`run_bar.pyw` puts `src/` on `sys.path` itself, so these work in a fresh clone
with nothing installed but PySide6. After `pip install -e .` the same flags work
as `python -m claude_usage_bar`.

- Log: `%APPDATA%\ClaudeUsageBar\logs\app.log`
- Settings: `%APPDATA%\ClaudeUsageBar\config.json`

If the bar disappears, it has most likely fallen back to floating mode — the log
says so. If token renewal ever goes wrong, `python run_bar.pyw --restore-creds`
puts the backup back. Every failed fetch is logged once with its reason (rate
limited, token expired, offline), and again when it recovers.

**The numbers don't match the Claude app.** The bar shows the account in
`.credentials.json` — whoever you last ran `claude /login` as — which need not
be the account the desktop app is signed in with. The detail panel names the
account; open **All accounts** to see the others.

## Privacy and credentials

This app touches your Claude OAuth token. In full:

- It reads Claude Code's token from `~/.claude/.credentials.json`, falling back
  to Windows Credential Manager.
- It calls exactly three endpoints, all Anthropic's:
  `api.anthropic.com/api/oauth/usage` to read the quota,
  `api.anthropic.com/api/oauth/profile` once per new login to learn whose
  account it is, and `console.anthropic.com/v1/oauth/token` to renew a token
  when it has to.
- **No telemetry, no analytics, no third-party host, ever.** Those three URLs
  are the only ones in the source.
- Nothing is sent anywhere else. What it stores: your settings, the log,
  backups of the credentials file it is about to rewrite, and — for
  [multiple accounts](#multiple-accounts) — a copy of each account's session in
  `%APPDATA%\ClaudeUsageBar\accounts\`. Those copies are live Claude tokens;
  treat that folder like `.credentials.json` itself. **Remove** in the accounts
  window deletes one.

**Read-only mode** (Settings → Account and startup) disables token renewal
entirely. See [Token renewal](#token-renewal-and-why-it-is-so-careful) for why
renewal needs care at all.

---

## How it works

### Data

`GET https://api.anthropic.com/api/oauth/usage` with Claude Code's OAuth token.
The response gives `five_hour` and `seven_day` percentages, `resets_at` times,
and per-model weekly windows when present.

The endpoint is undocumented, so the parser is deliberately forgiving: it
ignores fields it does not know, falls back to the `limits[]` array if the typed
blocks disappear, and shows `STALE` rather than crashing if the schema breaks
entirely. `tests/fixtures/` holds both shapes.

### Token renewal, and why it is so careful

An access token lives ~12 hours, and Claude Code's auth daemon is not persistent
(`idle 5s with no clients — exiting`). So if Claude Code is closed overnight the
token is dead by morning, and a read-only bar would die with it.

But Anthropic uses **refresh token rotation**: if two programs renew the same
token, one invalidates the other's session and the user has to `claude login`
again. The protocol makes that practically impossible:

1. Only step in when the token has under 2 minutes left
2. Take a file lock, then **re-read** — Claude Code may have just renewed it
3. If Claude Code is running, **wait**; leave renewal to it. The Claude desktop
   app is also `claude.exe` but never renews this token, so it is told apart by
   its install path and does not count
4. An idle Claude Code session never renews either, so the wait is capped: once
   the token has been dead for **10 minutes**, nobody is renewing it and doing
   it ourselves can no longer race anyone
5. Back up, POST, atomically swap the file — every other key, `mcpOAuth`
   included, is preserved

**Read-only mode** disables step 5 outright.

### Embedding in the taskbar: three measured approaches

| Approach | Visible | Paints |
|---|---|---|
| Qt window `SetParent`ed into `Shell_TrayWnd` | ✅ | ❌ Qt stops treating it as exposed after a cross-process SetParent |
| Topmost Qt window over the taskbar | ❌ covers the taskbar's own edge | ✅ |
| **Raw Win32 `WS_EX_LAYERED` child, rendered by Qt** | ✅ | ✅ |

The critical detail is `WS_EX_LAYERED`. A plain GDI child never appears even at
z-order 0 among its siblings, because the taskbar's
`Windows.UI.Composition.DesktopWindowContentBridge` composites over it.
`tools/spike_embed.py` builds both variants and reads the screen back to prove
it:

```
plain GDI child      z-order 0/7  pixels 0/3   -> invisible
WS_EX_LAYERED child  z-order 0/7  pixels 3/3   -> visible
```

So the window is raw Win32 and the pixels are Qt's. `ChildCanvas` owns an HWND
and blits a `QImage` on `WM_PAINT`; everything above it still draws with
`QPainter`.

Being an embedded child is free behaviour: taskbar auto-hide, fullscreen apps
and monitor changes need no code, because a child window moves and hides with
its parent. A layered child cannot blend with the taskbar's composited
background, so the background colour is sampled from the taskbar itself
(`sample_taskbar_color`) and matched exactly.

Because visibility comes from `WS_EX_LAYERED` and not from z-order, another
taskbar child drawing above us is not a problem — we nudge back to the top and
carry on. Only losing the taskbar as our parent counts as a real failure, and
three of those in a row demote to floating mode.

The canvas stays two logical pixels clear of the taskbar's top and bottom edge
(`TASKBAR_EDGE_INSET`). It has to: the canvas is opaque and blits every pixel it
owns, so a canvas as tall as the taskbar lands its first row on the shell's own
1px separator and wipes it out for exactly the width of the bar.

**Floating mode** is always ready: a vertical taskbar, no room, three failed
embeds, or a shell that refuses the child window outright (`CreateWindowExW`
fails with access denied) switch to it automatically. A refused child is not
retried — retrying every watchdog tick used to rebuild the window and flip its
size, which showed as the bar jumping around. The floating window is top-most
and sits in the taskbar's free strip, the same slot embedded mode uses, re-raised
each tick so clicking the taskbar does not bury it; with a vertical or
auto-hidden taskbar it sits just above the taskbar instead. It uses
`UpdateLayeredWindow` and gets real per-pixel alpha.

### Why the "service" is not a service

A real Windows Service runs in session 0 and cannot draw on the desktop. The
behaviour people actually want — up at logon, sitting in the background, managed
from the tray — is what a per-user logon entry gives you, with no elevation.

## Layout

```
src/claude_usage_bar/
├─ i18n.py           English source strings + Turkish catalogue, no Qt
├─ core/             no Qt, no Win32 - testable against fixtures
│  ├─ models.py         UsageSnapshot, LimitWindow, Severity
│  ├─ credentials.py    reading + cooperative renewal
│  ├─ accounts.py       saved accounts, mirroring, switching Claude Code
│  ├─ usage_client.py   endpoint + forgiving parser
│  └─ poller.py         scheduling, backoff, last-good data
├─ platform_win/     Win32 - no UI logic
│  ├─ taskbar.py        Shell_TrayWnd geometry, slot computation
│  ├─ child_canvas.py   raw HWND, QImage blit
│  ├─ embed.py          placement, watchdog, demotion to floating
│  ├─ processes.py      Claude Code vs desktop app, terminal sessions
│  ├─ autostart.py      logon entry
│  └─ singleton.py      single-instance lock
└─ ui/               widgets and drawing
   ├─ theme.py  bars.py  presenter.py
   ├─ tooltip.py  detail_panel.py  tray.py
   └─ notifier.py  settings_dialog.py  accounts_dialog.py
```

## Tests

```powershell
python -m pytest                        # 109 tests
python -m ruff check src tests tools
python tools/spike_embed.py             # taskbar embedding proof, needs a live desktop
powershell -File tools/grab_taskbar.ps1 shot.png -Above 2
```

`grab_taskbar.ps1` captures the real taskbar rectangle, read from the shell
rather than hardcoded, so a rendering change can be checked pixel by pixel.
`-Above 2` includes the shell's own separator line, which the bar must never
paint over.

Also verified by hand on the machine:

| Scenario | Result |
|---|---|
| Restarting explorer.exe | Handle died, fell back to floating, re-embedded 3s later |
| Taskbar auto-hide | Bar left the screen with its parent, no residue |
| HTTP 429 | Recovered on its own via backoff, dimmed the previous values |
| Threshold notification | Windows toast with the right text (now off by default) |
| Floating fallback | Real per-pixel alpha through `UpdateLayeredWindow` |

## Contributing

Issues and pull requests are welcome. A few conventions:

- Code, comments and log messages are English. Only strings the user reads go
  through `t()`.
- **Adding a language:** add a `{"English source": "translation"}` dict to
  `i18n.py`, register it in `_CATALOGUES` and `LANGUAGES`, done. Anything you
  leave out falls back to English rather than to a broken key.
- Run `python -m pytest` and `python -m ruff check src tests` before opening a PR.
- Layout and geometry decisions are pinned by `tests/test_layout.py`. If you
  change a metric, change the test and say in the message what you measured.

## License

MIT — see [LICENSE](LICENSE).

Not affiliated with Anthropic. "Claude" is Anthropic's trademark; this is an
unofficial third-party tool that reads an undocumented endpoint and may break
when it changes.
