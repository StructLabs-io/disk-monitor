#!/usr/bin/env python3
"""disk-monitor — interactive review of pending findings (macOS only)."""
from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path

if platform.system() != "Darwin":
    print("disk-monitor is macOS-only.", file=sys.stderr)
    sys.exit(2)

STATE_DIR = Path.home() / ".disk-monitor"
STATE_FILE = STATE_DIR / "state.json"
IGNORE_FILE = STATE_DIR / "ignore.json"
HISTORY_FILE = STATE_DIR / "history.log"


def load_json(p: Path, default):
    if not p.exists():
        return default
    try:
        return json.loads(p.read_text())
    except Exception:
        return default


def save_ignore(d: dict) -> None:
    IGNORE_FILE.write_text(json.dumps(d, indent=2))


def log_history(line: str) -> None:
    with HISTORY_FILE.open("a") as f:
        f.write(line + "\n")


def prompt(msg: str) -> str:
    try:
        return input(msg).strip().lower()
    except EOFError:
        return "q"


def execute(finding: dict) -> tuple[bool, str]:
    """Returns (success, message)."""
    action = finding["action"]
    path = Path(finding["path"])

    if action == "shell":
        cmd = finding.get("command")
        if not cmd:
            return False, "shell action with no command"
        try:
            subprocess.run(cmd, shell=True, check=True)
            return True, f"ran: {cmd}"
        except subprocess.CalledProcessError as e:
            return False, f"command failed: {e}"

    if not path.exists():
        return False, "path no longer exists"

    try:
        if action == "rm_rf":
            shutil.rmtree(path)
        elif action == "rm":
            path.unlink()
        elif action == "empty_dir":
            for child in path.iterdir():
                if child.is_dir() and not child.is_symlink():
                    shutil.rmtree(child)
                else:
                    child.unlink()
        else:
            return False, f"unknown action: {action}"
        return True, "deleted"
    except PermissionError as e:
        return False, f"permission denied (try: sudo rm …) — {e}"
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"


def run_auto_safe(dry_run: bool) -> int:
    """Non-interactive sweep: delete only findings flagged auto_safe and
    not locked. `--dry-run` prints what WOULD be deleted without touching it.

    Wired to a daily LaunchAgent (io.disk-monitor.autosafe) and also invoked
    by scan.py when free space is critical.
    """
    state = load_json(STATE_FILE, {})
    findings = state.get("findings", [])
    candidates = [
        f for f in findings
        if f.get("auto_safe")
        and not f.get("locked")
        and f.get("action") not in (None, "alert_only")
    ]
    if not candidates:
        print("auto-safe: nothing to sweep (no unlocked auto_safe findings)")
        return 0

    if dry_run:
        total = sum(f["size"] for f in candidates) / 1024 ** 3
        print(f"auto-safe DRY-RUN — {len(candidates)} item(s), ~{total:.2f} GB:")
        for f in candidates:
            print(f"  WOULD delete {f['id']} (~{f['size']/1024**3:.2f} GB) — {f['path']}")
        skipped = [f for f in findings if f not in candidates
                   and f.get("action") != "alert_only"]
        for f in skipped:
            why = "locked" if f.get("locked") else "not auto_safe"
            print(f"  keep    {f['id']} ({why})")
        return 0

    reclaimed = 0
    for f in candidates:
        size_gb = f["size"] / 1024 ** 3
        ok, msg = execute(f)
        ts = time.strftime("%Y-%m-%dT%H:%M:%S")
        if ok:
            reclaimed += f["size"]
            print(f"[auto-safe] ✓ {f['id']} — reclaimed ~{size_gb:.2f} GB")
            log_history(f"{ts} AUTOSAFE {f['id']} {size_gb:.2f}GB {f['path']}")
        else:
            print(f"[auto-safe] ✗ {f['id']}: {msg}")
            log_history(f"{ts} FAILED   {f['id']} {f['path']} :: {msg}")
    print(f"auto-safe reclaimed ~{reclaimed/1024**3:.2f} GB")
    return 0


def main() -> int:
    args = sys.argv[1:]
    if "--auto-safe" in args:
        return run_auto_safe(dry_run="--dry-run" in args)

    if not STATE_FILE.exists():
        print("No scan results yet. Run: disk-monitor-scan")
        return 0

    state = load_json(STATE_FILE, {})
    findings = state.get("findings", [])
    if not findings:
        print("Nothing to review. Disk is healthy.")
        return 0

    free_gb = state.get("free_bytes", 0) / 1024 ** 3
    print(f"\nFree space: {free_gb:.1f} GB · scanned {state.get('scanned_at_iso', '?')}")

    alerts = [f for f in findings if f["action"] == "alert_only"]
    actionable = [f for f in findings if f["action"] != "alert_only"]

    if alerts:
        print("\n== Alerts (informational, no action prompted) ==")
        for a in alerts:
            print(f"  • {a['label']}")
            print(f"      Size:   {a['size']/1024**3:.2f} GB")
            print(f"      Path:   {a['path']}")
            print(f"      Reason: {a['reason']}")

    if not actionable:
        print("\nNo actionable items.")
        return 0

    ignore = load_json(IGNORE_FILE, {})
    deleted_bytes = 0

    print(f"\n== Actionable ({len(actionable)}) ==")
    for i, f in enumerate(actionable, 1):
        path = Path(f["path"])

        # re-check size right before prompting in case it changed
        current_exists = path.exists() or f["action"] == "shell"
        if not current_exists:
            print(f"\n[{i}/{len(actionable)}] {f['label']} — already gone, skipping")
            continue

        size_gb = f["size"] / 1024 ** 3
        print(f"\n[{i}/{len(actionable)}] {f['label']}")
        print(f"    Path:    {f['path']}")
        print(f"    Size:    {size_gb:.2f} GB")
        print(f"    Reason:  {f['reason']}")

        if f.get("locked"):
            names = ", ".join(f.get("process_check", []) or ["?"])
            print(f"    ⚠ Locked: process running ({names}). Quit the app first; skipping.")
            continue

        if f["action"] == "shell":
            preview = f.get("command", "?")
        elif f["action"] == "rm_rf":
            preview = f"rm -rf '{f['path']}'"
        elif f["action"] == "rm":
            preview = f"rm '{f['path']}'"
        elif f["action"] == "empty_dir":
            preview = f"rm -rf '{f['path']}'/*"
        else:
            preview = f["action"]
        print(f"    Will run: {preview}")

        choice = prompt("    [d]elete / [s]kip / [n]ever / [q]uit ? ")
        if choice == "q":
            print("Quitting.")
            break
        if choice == "n":
            # use config from state file if present, else 30d default
            days = 30
            ignore[f["id"]] = time.time() + days * 86400
            save_ignore(ignore)
            print(f"    snoozed for {days} days")
            continue
        if choice != "d":
            print("    skipped")
            continue

        ok, msg = execute(f)
        ts = time.strftime("%Y-%m-%dT%H:%M:%S")
        if ok:
            deleted_bytes += f["size"]
            print(f"    ✓ {msg} — reclaimed ~{size_gb:.2f} GB")
            log_history(f"{ts} DELETED {f['id']} {size_gb:.2f}GB {f['path']}")
        else:
            print(f"    ✗ {msg}")
            log_history(f"{ts} FAILED  {f['id']} {f['path']} :: {msg}")

    # refresh state after work
    try:
        statv = os.statvfs("/")
        new_free_gb = (statv.f_bavail * statv.f_frsize) / 1024 ** 3
        print(f"\nReclaimed this session: ~{deleted_bytes/1024**3:.2f} GB")
        print(f"Free space now: {new_free_gb:.1f} GB")
    except Exception:
        pass

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
