"""Proactive helper: Generate macOS launchd plist and cron schedules for unattended runs."""

from __future__ import annotations

import html

from backend.config import PROJECT_ROOT


def generate_schedule_snippets(
    mode: str = "internal",
    profile_id: str = "immichslim_default",
    hour: int = 2,
    minute: int = 30,
    dry_run: bool = False,
) -> dict[str, str]:
    """Build sanitized launchd plist and crontab lines for running ImmichSlim CLI."""
    python_bin = str(PROJECT_ROOT / ".venv" / "bin" / "python3")
    dry_flag = " --dry-run" if dry_run else ""
    cli_args = ["-m", "backend.cli", "--mode", mode, "--profile", profile_id]
    if dry_run:
        cli_args.append("--dry-run")

    args_xml = "\n".join(f"        <string>{html.escape(a)}</string>" for a in [python_bin, *cli_args])
    plist = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>com.immichslim.nightly</string>
    <key>WorkingDirectory</key>
    <string>{html.escape(str(PROJECT_ROOT))}</string>
    <key>ProgramArguments</key>
    <array>
{args_xml}
    </array>
    <key>StartCalendarInterval</key>
    <dict>
        <key>Hour</key>
        <integer>{hour}</integer>
        <key>Minute</key>
        <integer>{minute}</integer>
    </dict>
    <key>StandardOutPath</key>
    <string>{html.escape(str(PROJECT_ROOT / "data" / "launchd.out.log"))}</string>
    <key>StandardErrorPath</key>
    <string>{html.escape(str(PROJECT_ROOT / "data" / "launchd.err.log"))}</string>
</dict>
</plist>"""

    cron_line = (
        f"{minute} {hour} * * * cd {PROJECT_ROOT} && "
        f"{python_bin} -m backend.cli --mode {mode} --profile {profile_id}{dry_flag} "
        f">> {PROJECT_ROOT}/data/cron.log 2>&1"
    )

    install_hint = (
        "Save plist to ~/Library/LaunchAgents/com.immichslim.nightly.plist and run:\n"
        "launchctl load -w ~/Library/LaunchAgents/com.immichslim.nightly.plist"
    )

    return {
        "launchd_plist": plist,
        "cron_line": cron_line,
        "install_hint": install_hint,
    }
