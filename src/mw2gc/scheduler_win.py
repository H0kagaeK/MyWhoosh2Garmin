"""Windows Task Scheduler management and optional desktop toast notifications."""

from __future__ import annotations

import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

TASK_NAME = "MyWhoosh2GarminSync"


@dataclass(frozen=True)
class ScheduleStatus:
    """Status of the Windows scheduled background sync task."""

    installed: bool
    state: str
    next_run: str | None = None
    last_run: str | None = None
    detail: str | None = None


def resolve_pythonw_executable() -> Path:
    """Prefer pythonw.exe in the active venv for headless background runs."""
    exe = Path(sys.executable)
    pythonw = exe.with_name("pythonw.exe")
    return pythonw if pythonw.is_file() else exe


def build_task_command() -> str:
    """Return the exact command line registered in Windows Task Scheduler."""
    python_exe = resolve_pythonw_executable()
    return f'"{python_exe}" -m mw2gc.cli sync --quiet'


def send_windows_toast(title: str, message: str) -> None:
    """Show a non-blocking Windows 10/11 toast notification if winotify is available."""
    if sys.platform != "win32":
        return
    try:
        from winotify import Notification

        toast = Notification(
            app_id="MyWhoosh2Garmin (mw2gc)",
            title=title,
            msg=message,
            duration="short",
        )
        toast.show()
    except Exception:
        pass


def install_windows_schedule(interval_minutes: int = 20) -> str:
    """Register or update a per-user Windows Task Scheduler task."""
    if sys.platform != "win32":
        raise RuntimeError("Windows Task Scheduler integration is only supported on Windows.")
    if interval_minutes < 5 or interval_minutes > 1439:
        raise ValueError("interval_minutes must be between 5 and 1439.")

    python_exe = str(resolve_pythonw_executable())
    ps_script = f"""
$ErrorActionPreference = 'Stop'
$action = New-ScheduledTaskAction -Execute '{python_exe}' -Argument '-m mw2gc.cli sync --quiet'
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes {interval_minutes})
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Minutes 10)
Register-ScheduledTask -TaskName '{TASK_NAME}' -Action $action -Trigger $trigger -Settings $settings -Description 'Automatically harvest MyWhoosh rides, spoof Garmin device FIT metadata, and upload to Garmin Connect' -Force | Out-Null
Write-Output "Installed {TASK_NAME} every {interval_minutes} minutes."
"""
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or proc.stdout.strip() or "Failed to install task.")
    return proc.stdout.strip()


def remove_windows_schedule() -> str:
    """Remove the Windows Task Scheduler task if present."""
    if sys.platform != "win32":
        raise RuntimeError("Windows Task Scheduler integration is only supported on Windows.")
    ps_script = f"""
$ErrorActionPreference = 'Stop'
if (Get-ScheduledTask -TaskName '{TASK_NAME}' -ErrorAction SilentlyContinue) {{
    Unregister-ScheduledTask -TaskName '{TASK_NAME}' -Confirm:$false
    Write-Output "Removed {TASK_NAME}."
}} else {{
    Write-Output "Task {TASK_NAME} was not installed."
}}
"""
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or proc.stdout.strip() or "Failed to remove task.")
    return proc.stdout.strip()


def get_windows_schedule_status() -> ScheduleStatus:
    """Query Windows Task Scheduler for the current task state."""
    if sys.platform != "win32":
        return ScheduleStatus(installed=False, state="unsupported", detail="Non-Windows OS")
    ps_script = f"""
$task = Get-ScheduledTask -TaskName '{TASK_NAME}' -ErrorAction SilentlyContinue
if ($null -eq $task) {{
    Write-Output "NOT_INSTALLED"
}} else {{
    $info = Get-ScheduledTaskInfo -TaskName '{TASK_NAME}'
    Write-Output ("INSTALLED|" + $task.State + "|" + $info.NextRunTime + "|" + $info.LastRunTime)
}}
"""
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return ScheduleStatus(
            installed=False,
            state="error",
            detail=proc.stderr.strip() or proc.stdout.strip(),
        )
    out = proc.stdout.strip()
    if out == "NOT_INSTALLED" or not out:
        return ScheduleStatus(installed=False, state="not_installed")
    parts = out.split("|", 3)
    if len(parts) == 4 and parts[0] == "INSTALLED":
        return ScheduleStatus(
            installed=True,
            state=parts[1],
            next_run=parts[2] or None,
            last_run=parts[3] or None,
        )
    return ScheduleStatus(installed=True, state="unknown", detail=out)
