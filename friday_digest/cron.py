"""Scheduling: a launchd LaunchAgent on macOS, a crontab line elsewhere.

The newsletter gate is "4 consecutive private Friday digests actually generated
by cron" — this module is how the digest becomes cron's job instead of yours.
"""

from __future__ import annotations

import os
import plistlib
import subprocess
import sys
from pathlib import Path

from . import UserError

LABEL = "com.friday-digest"


def plist_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def parse_hhmm(value: str) -> tuple[int, int]:
    try:
        hour_s, minute_s = value.split(":")
        hour, minute = int(hour_s), int(minute_s)
    except ValueError:
        raise UserError(f"time must look like 13:00, got {value!r}") from None
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise UserError(f"time out of range: {value!r}")
    return hour, minute


def _launchd_weekday(py_weekday: int) -> int:
    # datetime: Monday=0..Sunday=6 -> launchd/cron: Sunday=0..Saturday=6
    return (py_weekday + 1) % 7


def run_command(root: Path) -> list[str]:
    return [
        sys.executable,
        "-m",
        "friday_digest",
        "--dir",
        str(root),
        "run",
        "--cron",
    ]


def build_plist(root: Path, hour: int, minute: int, py_weekday: int) -> bytes:
    logs = root / "logs"
    data = {
        "Label": LABEL,
        "ProgramArguments": run_command(root),
        "WorkingDirectory": str(root),
        "StartCalendarInterval": {
            "Weekday": _launchd_weekday(py_weekday),
            "Hour": hour,
            "Minute": minute,
        },
        "StandardOutPath": str(logs / "cron.log"),
        "StandardErrorPath": str(logs / "cron.err"),
        "RunAtLoad": False,
        "EnvironmentVariables": {
            "PATH": "/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin",
        },
    }
    return plistlib.dumps(data)


def crontab_line(root: Path, hour: int, minute: int, py_weekday: int) -> str:
    cmd = " ".join(run_command(root))
    dow = _launchd_weekday(py_weekday)
    return f"{minute} {hour} * * {dow} {cmd} >> {root / 'logs' / 'cron.log'} 2>&1"


def _launchctl(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["launchctl", *args], capture_output=True, text=True, check=False
    )


def install(root: Path, time_str: str, py_weekday: int) -> str:
    if sys.platform != "darwin":
        line = crontab_line(root, *parse_hhmm(time_str), py_weekday)
        raise UserError(
            "launchd install is macOS-only; add this line with `crontab -e`:\n" + line
        )
    hour, minute = parse_hhmm(time_str)
    (root / "logs").mkdir(exist_ok=True)
    path = plist_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(build_plist(root, hour, minute, py_weekday))

    uid = os.getuid()
    _launchctl("bootout", f"gui/{uid}", str(path))  # ok if it was not loaded
    result = _launchctl("bootstrap", f"gui/{uid}", str(path))
    if result.returncode != 0:
        legacy = _launchctl("load", "-w", str(path))
        if legacy.returncode != 0:
            raise UserError(
                f"wrote {path} but launchctl failed: "
                f"{(result.stderr or legacy.stderr).strip()}"
            )
    weekday_name = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"][py_weekday]
    return (
        f"installed {path}\n"
        f"schedule: every {weekday_name} at {hour:02d}:{minute:02d} "
        f"(logs in {root / 'logs'})"
    )


def uninstall() -> str:
    path = plist_path()
    if sys.platform == "darwin" and path.exists():
        _launchctl("bootout", f"gui/{os.getuid()}", str(path))
    if path.exists():
        path.unlink()
        return f"removed {path}"
    return "no LaunchAgent installed"


def status() -> dict:
    path = plist_path()
    installed = path.exists()
    loaded = False
    if sys.platform == "darwin":
        result = _launchctl("list")
        loaded = any(
            line.split()[-1] == LABEL
            for line in result.stdout.splitlines()
            if line.strip()
        )
    return {"installed": installed, "loaded": loaded, "path": str(path)}
