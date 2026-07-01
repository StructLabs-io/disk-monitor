#!/usr/bin/env python3
"""disk-monitor — hourly scan (macOS only).

Walks configured targets, writes findings to ~/.disk-monitor/state.json,
and posts a macOS notification when something new crosses its threshold.

The scan itself never deletes. When free space is below the critical
threshold it may delegate an auto-safe sweep to review.py (which deletes
only findings flagged `auto_safe` and not `locked`). Pair with review.py
for interactive cleanup.
"""
from __future__ import annotations

import glob as globmod
import json
import os
import platform
import subprocess
import sys
import time
from pathlib import Path

try:
    import yaml
except ImportError:
    print("error: pyyaml not installed. Run: pip3 install --user pyyaml", file=sys.stderr)
    sys.exit(2)


# ---------- macOS guard ----------

if platform.system() != "Darwin":
    print("disk-monitor is macOS-only.", file=sys.stderr)
    sys.exit(2)


# ---------- paths ----------

REPO_DIR = Path(__file__).resolve().parent
STATE_DIR = Path.home() / ".disk-monitor"
STATE_DIR.mkdir(parents=True, exist_ok=True)
(STATE_DIR / "log").mkdir(exist_ok=True)


# ---------- config loading (defaults + local overrides) ----------

def load_yaml(path: Path):
    if not path.exists():
        return None
    try:
        return yaml.safe_load(path.read_text())
    except Exception as e:
        print(f"warn: failed to parse {path}: {e}", file=sys.stderr)
        return None


def load_config() -> dict:
    cfg = load_yaml(REPO_DIR / "config.yaml") or {}
    local = load_yaml(STATE_DIR / "config.local.yaml") or {}
    cfg.update(local)
    return cfg


def load_targets() -> list[dict]:
    defaults = load_yaml(REPO_DIR / "targets.yaml") or []
    local = load_yaml(STATE_DIR / "targets.local.yaml") or []

    # merge by id (local overrides defaults; new ids appended)
    by_id: dict[str, dict] = {}
    for t in defaults:
        if "id" not in t:
            continue
        by_id[t["id"]] = t
    for t in local:
        if "id" not in t:
            continue
        by_id[t["id"]] = t
    return list(by_id.values())


# ---------- filesystem helpers ----------

def expand(p: str) -> Path:
    return Path(os.path.expanduser(p))


def du_bytes(p: Path) -> int:
    """Disk usage in bytes via `du -sk` (KiB)."""
    if not p.exists():
        return 0
    try:
        out = subprocess.run(
            ["du", "-sk", str(p)],
            capture_output=True, text=True, timeout=120,
        )
        if out.returncode != 0 or not out.stdout.strip():
            return 0
        return int(out.stdout.split()[0]) * 1024
    except Exception:
        return 0


def human_size(n: int) -> str:
    """Compact human-readable size for notifications: 11G, 3.1G, 187M."""
    gb = n / 1024 ** 3
    if gb >= 10:
        return f"{gb:.0f}G"
    if gb >= 1:
        return f"{gb:.1f}G"
    return f"{n / 1024 ** 2:.0f}M"


def write_state(state: dict) -> None:
    """Write state.json via temp + atomic rename.

    A full disk (ENOSPC / Errno 28) must not crash the whole scan — the
    watchdog is most needed exactly when the disk is full. On failure we log
    to stderr (captured in log/scan.err) and carry on; notify() works off the
    in-memory state dict, so alerts still fire.
    """
    dest = STATE_DIR / "state.json"
    tmp = STATE_DIR / "state.json.tmp"
    try:
        tmp.write_text(json.dumps(state, indent=2))
        os.replace(tmp, dest)
    except OSError as e:
        print(f"warn: could not write {dest} ({e}) — disk may be full; "
              f"keeping previous state.json", file=sys.stderr)
        try:
            tmp.unlink()
        except OSError:
            pass


def newest_mtime(p: Path) -> float:
    """Most recent mtime among p and its children. 0 if absent."""
    if not p.exists():
        return 0.0
    try:
        if p.is_file():
            return p.stat().st_mtime
        out = subprocess.run(
            ["find", str(p), "-print0"],
            capture_output=True, text=False, timeout=120,
        )
        if out.returncode != 0:
            return p.stat().st_mtime
        latest = 0.0
        for entry in out.stdout.split(b"\x00"):
            if not entry:
                continue
            try:
                m = os.stat(entry).st_mtime
                if m > latest:
                    latest = m
            except OSError:
                continue
        return latest or p.stat().st_mtime
    except Exception:
        try:
            return p.stat().st_mtime
        except OSError:
            return 0.0


def process_running(names: list[str]) -> bool:
    if not names:
        return False
    try:
        out = subprocess.run(
            ["pgrep", "-f", "|".join(names)],
            capture_output=True, text=True, timeout=10,
        )
        return bool(out.stdout.strip())
    except Exception:
        return False


# ---------- browser-profile resolution ----------

def resolve_browser_profiles(target: dict) -> list[dict]:
    """Walk a browser's user-data directory, label profiles by friendly name."""
    base = expand(target["base"])
    local_state_path = expand(target["local_state"])
    threshold = float(target.get("per_profile_gb", 1)) * 1024 ** 3

    if not base.exists():
        return []

    name_map: dict[str, dict] = {}
    if local_state_path.exists():
        try:
            ls = json.loads(local_state_path.read_text())
            name_map = ls.get("profile", {}).get("info_cache", {}) or {}
        except Exception:
            name_map = {}

    findings = []
    for sub in sorted(base.iterdir()):
        if not sub.is_dir():
            continue
        if sub.name != "Default" and not sub.name.startswith("Profile "):
            continue
        size = du_bytes(sub)
        if size < threshold:
            continue
        meta = name_map.get(sub.name, {})
        friendly = meta.get("user_name") or meta.get("name") or sub.name
        browser_label = target["id"].replace("_profiles", "").replace("_", " ").title()
        findings.append({
            "id": f"{target['id']}:{sub.name}",
            "label": f"{browser_label} profile '{friendly}' ({sub.name})",
            "short": f"{browser_label} '{friendly}'",
            "path": str(sub),
            "size": size,
            "action": "alert_only",
            "reason": "Browser profile over threshold — alert only (close browser to clean manually)",
            "locked": False,
            "auto_safe": False,
            "process_check": [],
        })
    return findings


# ---------- scan ----------

def scan() -> dict:
    cfg = load_config()
    targets = load_targets()

    ignore_path = STATE_DIR / "ignore.json"
    ignore: dict[str, float] = {}
    if ignore_path.exists():
        try:
            ignore = json.loads(ignore_path.read_text())
        except Exception:
            ignore = {}

    now = time.time()
    findings: list[dict] = []

    for t in targets:
        tid = t.get("id")
        if not tid:
            continue
        if ignore.get(tid, 0) > now:
            continue

        if t.get("type") == "browser_profiles":
            for f in resolve_browser_profiles(t):
                if ignore.get(f["id"], 0) > now:
                    continue
                findings.append(f)
            continue

        if t.get("type") == "glob":
            matches = [Path(p) for p in globmod.glob(os.path.expanduser(t["path"]))]
            total = sum(du_bytes(m) for m in matches)
            min_size = float(t.get("min_size_gb", 0)) * 1024 ** 3
            if total < min_size:
                continue
            findings.append({
                "id": tid,
                "label": t.get("short", tid),
                "short": t.get("short", tid),
                "path": t["path"],
                "size": total,
                "action": t.get("action", "alert_only"),
                "command": t.get("command"),
                "reason": t.get("reason", ""),
                "locked": process_running(t.get("process_check", [])),
                "auto_safe": bool(t.get("auto_safe", False)),
                "process_check": t.get("process_check", []),
                "match_count": len(matches),
            })
            continue

        path = expand(t["path"])
        size = du_bytes(path)
        min_size = float(t.get("min_size_gb", 0)) * 1024 ** 3
        if size < min_size:
            continue

        if "stale_days" in t:
            mtime = newest_mtime(path)
            if mtime and (now - mtime) / 86400.0 < float(t["stale_days"]):
                continue

        locked = process_running(t.get("process_check", []))

        findings.append({
            "id": tid,
            "label": tid,
            "short": t.get("short", tid),
            "path": str(path),
            "size": size,
            "action": t.get("action", "alert_only"),
            "command": t.get("command"),
            "reason": t.get("reason", ""),
            "locked": locked,
            "auto_safe": bool(t.get("auto_safe", False)),
            "process_check": t.get("process_check", []),
        })

    # disk usage on /
    statv = os.statvfs("/")
    free = statv.f_bavail * statv.f_frsize

    state = {
        "scanned_at": now,
        "scanned_at_iso": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(now)),
        "free_bytes": free,
        "critical_free_gb": cfg.get("critical_free_gb", 10),
        "findings": findings,
    }
    write_state(state)
    return state


# ---------- notification ----------

def notify(state: dict, cfg: dict) -> None:
    findings = state["findings"]
    if not findings:
        return

    notified_path = STATE_DIR / "last_notified.json"
    prev: dict[str, float] = {}
    if notified_path.exists():
        try:
            prev = json.loads(notified_path.read_text())
        except Exception:
            prev = {}

    now = time.time()
    cooldown = float(cfg.get("notify_cooldown_hours", 24)) * 3600
    urgent = state["free_bytes"] < float(cfg.get("critical_free_gb", 10)) * 1024 ** 3

    new_ids = [f["id"] for f in findings if (now - prev.get(f["id"], 0)) >= cooldown]

    if not new_ids and not urgent:
        return

    total_gb = sum(f["size"] for f in findings) / 1024 ** 3
    free_gb = state["free_bytes"] / 1024 ** 3

    # Where is the space? Top 3 reclaimable findings, ranked by size.
    top = sorted(findings, key=lambda f: f["size"], reverse=True)[:3]
    top_str = " · ".join(f"{f.get('short') or f['label']} {human_size(f['size'])}"
                         for f in top)
    top_line = f" Top reclaim: {top_str}." if top_str else ""

    title = "Disk monitor — URGENT" if urgent else "Disk monitor"
    if urgent:
        body = (f"Free space {free_gb:.1f} GB. "
                f"{len(findings)} items, ~{total_gb:.1f} GB reclaimable."
                f"{top_line} Run: disk-review")
    else:
        body = (f"{len(findings)} items, ~{total_gb:.1f} GB reclaimable."
                f"{top_line} Run: disk-review")

    # AppleScript-quote: backslash and double-quote
    safe_body = body.replace("\\", "\\\\").replace('"', '\\"')
    safe_title = title.replace("\\", "\\\\").replace('"', '\\"')

    try:
        subprocess.run(
            ["osascript", "-e",
             f'display notification "{safe_body}" with title "{safe_title}"'],
            timeout=10,
        )
    except Exception as e:
        print(f"warn: notification failed: {e}", file=sys.stderr)

    for fid in new_ids:
        prev[fid] = now
    notified_path.write_text(json.dumps(prev, indent=2))


# ---------- entry ----------

def maybe_auto_safe_sweep(state: dict, cfg: dict) -> None:
    """When free space is critical, delegate an auto-safe sweep to review.py.

    Scan stays read-only — deletion happens in a separate review.py process,
    and only for findings flagged `auto_safe` and not `locked`.
    """
    if not cfg.get("auto_safe_on_critical", True):
        return
    urgent = state["free_bytes"] < float(cfg.get("critical_free_gb", 10)) * 1024 ** 3
    if not urgent:
        return
    if not any(f.get("auto_safe") and not f.get("locked") for f in state["findings"]):
        return
    print("free space critical — running auto-safe sweep", file=sys.stderr)
    try:
        subprocess.run(
            [sys.executable, str(REPO_DIR / "review.py"), "--auto-safe"],
            timeout=600,
        )
    except Exception as e:
        print(f"warn: auto-safe sweep failed: {e}", file=sys.stderr)


def main() -> int:
    cfg = load_config()
    state = scan()
    notify(state, cfg)
    maybe_auto_safe_sweep(state, cfg)
    free_gb = state["free_bytes"] / 1024 ** 3
    total_gb = sum(f["size"] for f in state["findings"]) / 1024 ** 3
    print(f"scan ok · free {free_gb:.1f} GB · findings {len(state['findings'])} "
          f"(~{total_gb:.1f} GB reclaimable)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
