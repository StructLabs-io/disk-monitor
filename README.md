# disk-monitor

An hourly disk-space watchdog for **macOS**. Watches a configurable list of common space hogs (browser caches, build artifacts, VM images, sleep image, Trash, etc.), notifies you when something crosses its threshold, and lets you review and delete on your own schedule with `disk-review`.

**Not destructive by default.** Nothing is ever deleted without your explicit `[d]elete` confirmation in the review prompt.

## Platform

**macOS only.** disk-monitor uses macOS-specific APIs and conventions:

- `launchd` (`launchctl`, LaunchAgent plist) for scheduling
- `osascript` for native notifications
- macOS-specific paths (`~/Library/Application Support`, `/private/var/vm/sleepimage`, etc.)
- `du`, `find`, `pgrep`, `lsof` flags assume BSD versions

The scanner refuses to run on non-macOS systems.

## What it watches (defaults)

| Target | Threshold | Action |
|---|---|---|
| Claude Desktop VM bundles | >1 GB, stale 14d | propose delete |
| Docker installer leftovers | >500 MB | propose delete |
| macOS sleep image | >1 GB | propose delete (regenerates) |
| Chrome cache | >2 GB | propose delete |
| Brave cache | >1 GB | propose delete |
| Homebrew cache | >500 MB | propose `brew cleanup -s` |
| Trash | >1 GB | propose empty |
| Xcode DerivedData | >1 GB | propose delete |
| iOS device backups | >2 GB | **alert only — never auto-deletes user data** |
| pnpm store | >2 GB | propose `pnpm store prune` |
| Chrome / Brave profiles | >1 GB each | **alert only**, resolves friendly name from `Local State` |

All thresholds and the full list are user-editable. See [CONFIG.md](CONFIG.md).

## How it works

1. A LaunchAgent runs `scan.py` once an hour at a random minute (chosen at install time).
2. The scanner walks each target, computes its size and last-modified time, and writes findings to `~/.disk-monitor/state.json`.
3. If something new crosses its threshold (and a 24h per-item cooldown has expired), a macOS notification appears: *"Disk monitor: N items, ~X GB reclaimable. Run: disk-review"*.
4. You run `disk-review` whenever you want. It walks pending items one at a time and prompts `[d]elete  [s]kip  [n]ever  [q]uit`.
5. Deletions are logged to `~/.disk-monitor/history.log`.

The scanner is **read-only**. The review tool is the only thing that ever deletes.

## Install

Requires Python 3.9+ (ships with macOS 12+). All other dependencies install into a self-contained venv — your system Python is not touched.

```bash
git clone https://github.com/YOUR-USERNAME/disk-monitor.git
cd disk-monitor
./install.sh
```

`install.sh` will:

- Create a venv at `~/.disk-monitor/venv` and install `pyyaml` into it
- Pick a random minute 0–59 and write `~/Library/LaunchAgents/io.disk-monitor.plist` pointing at the venv's Python
- `launchctl load` the agent so the first scan runs immediately, then hourly at that minute
- Drop tiny wrapper scripts `disk-review` and `disk-monitor-scan` into `~/bin/` (add to your `PATH` if not already)
- Create `~/.disk-monitor/` for state, logs, and your local overrides

To uninstall: `./uninstall.sh` (removes the plist and symlinks; leaves `~/.disk-monitor/` so your history isn't lost).

## Usage

```bash
disk-review                    # review pending findings interactively
disk-monitor-scan              # force a scan right now (don't wait for hourly)
cat ~/.disk-monitor/state.json # see current findings as JSON
tail ~/.disk-monitor/history.log
```

## Customization

Read [CONFIG.md](CONFIG.md). Short version: copy `targets.local.yaml.example` → `~/.disk-monitor/targets.local.yaml` and edit. The local file overrides defaults and is gitignored. Same pattern for `config.local.yaml`.

## Privacy

disk-monitor never sends data anywhere. Everything stays on your machine. The only "alerts" are local macOS notifications. There is no telemetry, no analytics, no cloud sync.

## License

MIT — see [LICENSE](LICENSE).

## Contributing

PRs welcome. Don't commit personal paths in `targets.yaml` — use `targets.local.yaml` for anything user-specific. See CONFIG.md.
