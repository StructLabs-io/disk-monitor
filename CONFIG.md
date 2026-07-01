# Configuration

disk-monitor uses a **two-layer config system** so the project can be open-sourced without ever shipping personal paths or thresholds.

## The two layers

| Layer | File | Committed? | Purpose |
|---|---|---|---|
| **Defaults** | `targets.yaml`, `config.yaml` | Yes | Generic, safe defaults that apply to any macOS user |
| **Local overrides** | `~/.disk-monitor/targets.local.yaml`, `~/.disk-monitor/config.local.yaml` | **No** (gitignored) | Your personal customizations |

Both files are loaded at scan time. The local file overrides the defaults.

### Rules

- **Defaults must be impersonal.** No usernames, no machine-specific hostnames, no paths that only exist on the maintainer's machine, no real email addresses. Use `~` for home, and only paths that exist on a default macOS install or for widely-used apps (Chrome, Docker, etc.).
- **Local files override by ID.** If a target in `targets.local.yaml` has the same `id` as one in `targets.yaml`, the local one wins (full replace, not merge). If the ID is new, it's added.
- **Local files are never committed.** Both `*.local.yaml` are in `.gitignore`. The `*.local.yaml.example` files in the repo are templates — copy them, don't edit them.

## Quick start — customize for yourself

```bash
cp targets.local.yaml.example ~/.disk-monitor/targets.local.yaml
cp config.local.yaml.example  ~/.disk-monitor/config.local.yaml
$EDITOR ~/.disk-monitor/targets.local.yaml
```

Then run `disk-monitor-scan` to test.

## `config.yaml` keys

```yaml
# Free-space threshold (GB) below which all findings are flagged urgent
critical_free_gb: 10

# Per-item cooldown (hours) after "skip" — don't re-notify within this window
skip_cooldown_hours: 24

# Per-item snooze (days) after "never" — disappears from queue this long
never_snooze_days: 30

# Notifications: how many hours between repeated notifications for the same
# finding (browser profile alerts use this)
notify_cooldown_hours: 24

# When free space is below critical_free_gb, let a scan delegate an auto-safe
# sweep to review.py (deletes only targets flagged `auto_safe` and not
# `locked`). The daily io.disk-monitor.autosafe LaunchAgent runs the same
# sweep regardless. Set false to rely on the daily job / manual review only.
auto_safe_on_critical: true

# Path to the local override file (default below; rarely overridden)
local_state_dir: ~/.disk-monitor
```

## `targets.yaml` target schema

Each target is a YAML object. Required fields depend on `type`.

### Standard target (file or directory)

```yaml
- id: unique_identifier              # required, used for state/cooldown tracking
  path: "~/some/path"                # required, tilde-expanded
  min_size_gb: 1                     # only flag if size ≥ this
  stale_days: 14                     # optional: only flag if no file modified within this window
  action: rm_rf                      # rm_rf | rm | shell | empty_dir | alert_only
  command: "brew cleanup -s"         # required when action == shell
  reason: "Why this is safe to clear" # shown in review prompt
  process_check: ["Claude"]          # optional: pgrep names; if running, target is "locked"
  short: "Claude VM"                 # optional: compact label for the ranked notification line
  auto_safe: true                    # optional: eligible for the non-interactive auto-safe sweep
```

### Glob target (many matching paths, summed)

```yaml
- id: browser_code_sign_clones
  type: glob
  path: "/private/var/folders/*/*/X/*.code_sign_clone"   # shell-style glob
  min_size_gb: 0.5                   # flag only if the SUM of matches ≥ this
  action: shell
  command: "rm -rf /private/var/folders/*/*/X/*.code_sign_clone"
  reason: "Delete only when Chrome/Brave is not running"
  process_check: ["Google Chrome", "Brave Browser"]  # locked while a browser is live
  short: "code-sign clones"
```

A glob target expands to all matching paths, sums their size into one finding,
and (via `process_check`) marks itself `locked` whenever a matching process is
running. Use `action: shell` with a glob `rm -rf` so every match is removed.

### Browser-profile target

```yaml
- id: chrome_profiles
  type: browser_profiles
  base: "~/Library/Application Support/Google/Chrome"
  local_state: "~/Library/Application Support/Google/Chrome/Local State"
  per_profile_gb: 1
  action: alert_only   # browsers are always alert-only — killing them mid-write loses session data
```

The scanner reads each profile's friendly name from the `Local State` JSON so alerts say *"Chrome profile 'you@example.com' (Profile 3) is 2.4 GB"* instead of the opaque directory name.

## Actions

| Action | What it does | Notes |
|---|---|---|
| `rm_rf` | `shutil.rmtree(path)` | for directories |
| `rm` | `path.unlink()` | for single files (e.g. sleep image) |
| `empty_dir` | deletes children of `path`, keeps `path` itself | for Trash |
| `shell` | runs `command` as a shell command | use sparingly; trusts the command |
| `alert_only` | notification only, never proposed for deletion | for things you should never auto-delete (iOS backups) or anything risky (browser profiles) |

## Auto-safe self-heal

Targets flagged `auto_safe: true` are eligible for a **non-interactive sweep**
that deletes them without a prompt — only ever the unambiguously-regenerating
caches (Homebrew, npm, Codex/HF/puppeteer/node-gyp caches, the stale Claude
Desktop updater). A finding is swept only when **all** hold: `auto_safe` is set,
it is **not** `locked` (no owning process running), and its action is not
`alert_only`.

Never mark `auto_safe`: the Claude VM bundle, browser profiles, browser
code-sign clones, the sleep image, iOS backups, Xcode DeviceSupport — anything
holding regenerable-only-at-cost or irreplaceable data. Those stay alert-only or
manual-review.

Run it manually:

```bash
disk-autosafe --dry-run   # print what WOULD be deleted, delete nothing
disk-autosafe             # delete all unlocked auto_safe findings
```

It also runs on a schedule (the daily `io.disk-monitor.autosafe` LaunchAgent)
and is triggered by a scan when free space drops below `critical_free_gb`
(unless `auto_safe_on_critical: false`). Deletions are logged to
`history.log` with an `AUTOSAFE` tag.

## Privacy guarantees

- Nothing leaves your machine. No HTTP requests, no telemetry, no logs uploaded.
- Your `targets.local.yaml` is gitignored — even if you fork and push, your personal paths don't leak.
- The notification text is built locally; macOS shows it through the standard Notification Center.

## Auditing what disk-monitor knows about you

Everything personal lives under `~/.disk-monitor/`:

```bash
ls ~/.disk-monitor/
# config.local.yaml      ← your overrides
# targets.local.yaml     ← your overrides
# state.json             ← current scan findings (paths + sizes)
# ignore.json            ← items you said "never" to, with expiry
# history.log            ← what was deleted, when, how much
# last_notified.json     ← cooldown tracking
# log/scan.{out,err}     ← launchd stdout/stderr
```

You can `rm -rf ~/.disk-monitor` at any time. The next scan rebuilds it.

## Contributing changes

If you want to add a new generic target to `targets.yaml`, make sure:

1. The path exists on a default macOS install OR a widely-used app (Chrome, Docker, VS Code, Xcode, Homebrew).
2. The default threshold is high enough that most users won't see noise on day 1.
3. The `reason` field clearly states what's lost on delete (e.g. "rebuilds on next run", "regenerates automatically").
4. Anything risky (user data, app state that can't be regenerated) is `alert_only`.

Personal targets — your own project directories, custom paths, employer-specific paths — go in `targets.local.yaml`, never in the committed `targets.yaml`.
