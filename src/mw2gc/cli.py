"""Command-line interface for MyWhoosh-to-Garmin (mw2gc)."""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.table import Table

from mw2gc.config import (
    DEVICE_PRESETS,
    KEYRING_GARMIN_USER,
    KEYRING_MYWHOOSH_USER,
    AppConfig,
    AppPaths,
    generate_synthetic_unit_id,
    get_secret,
    load_config,
    save_config,
    store_secret,
)
from mw2gc.fit_spoofer import FitSpoofError, inspect_fit_bytes, spoof_fit_bytes
from mw2gc.garmin_uploader import (
    GarminConnectUploader,
    GarminUploaderError,
)
from mw2gc.mywhoosh_client import (
    CloudMyWhooshHarvester,
    MyWhooshHarvesterError,
)
from mw2gc.scheduler_win import (
    get_windows_schedule_status,
    install_windows_schedule,
    remove_windows_schedule,
    send_windows_toast,
)
from mw2gc.state_db import StateStore
from mw2gc.sync_service import SyncLockError, SyncService

app = typer.Typer(
    name="mw2gc",
    help="Automatically harvest MyWhoosh rides, spoof Garmin Edge FIT metadata, and upload to Garmin Connect.",
    no_args_is_help=True,
)
schedule_app = typer.Typer(help="Manage the Windows Task Scheduler background sync job.")
app.add_typer(schedule_app, name="schedule")

console = Console()


def _configure_logging(paths: AppPaths, quiet: bool) -> None:
    paths.ensure_dirs()
    root_logger = logging.getLogger("mw2gc")
    root_logger.setLevel(logging.INFO)
    root_logger.handlers.clear()

    file_handler = RotatingFileHandler(
        paths.log_file,
        maxBytes=1_000_000,
        backupCount=3,
        encoding="utf-8",
    )
    file_handler.setFormatter(
        logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    )
    root_logger.addHandler(file_handler)

    if not quiet:
        stream_handler = logging.StreamHandler()
        stream_handler.setLevel(logging.WARNING)
        stream_handler.setFormatter(logging.Formatter("[%(levelname)s] %(message)s"))
        root_logger.addHandler(stream_handler)


def _get_paths(home: Path | None = None) -> AppPaths:
    return AppPaths.from_home(home)


@app.command()
def gui() -> None:
    """Launch the desktop GUI for selecting, spoofing, and uploading rides."""
    from mw2gc.gui import launch_gui

    launch_gui()


@app.command()
def init() -> None:
    """Interactive setup wizard for accounts, device profile, and Windows Credential Manager."""
    paths = _get_paths()
    existing = load_config(paths)

    console.print("[bold cyan]MyWhoosh -> Garmin (mw2gc) Setup[/bold cyan]")
    mw_email = typer.prompt("MyWhoosh email", default=existing.mywhoosh_email or "")
    mw_password = typer.prompt(
        "MyWhoosh password (stored in Windows Credential Manager)",
        hide_input=True,
    )

    garmin_email = typer.prompt("Garmin Connect email", default=existing.garmin_email or "")
    garmin_password = typer.prompt(
        "Garmin Connect password (stored in Windows Credential Manager)",
        hide_input=True,
    )

    preset_keys = ", ".join(DEVICE_PRESETS.keys())
    preset_choice = typer.prompt(
        f"Garmin device profile to spoof ({preset_keys})",
        default=existing.device_preset,
    ).strip().lower()
    if preset_choice not in DEVICE_PRESETS:
        console.print(f"[red]Invalid preset '{preset_choice}'. Choose one of: {preset_keys}[/red]")
        raise typer.Exit(code=1)

    custom_product_id = existing.custom_product_id
    custom_device_name = existing.custom_device_name
    if preset_choice == "custom":
        custom_product_id = typer.prompt("Custom Garmin Product ID (1-65535)", default=existing.custom_product_id, type=int)
        custom_device_name = f"Custom Garmin ({custom_product_id})"

    default_serial = existing.serial_number or generate_synthetic_unit_id()
    serial_str = typer.prompt(
        "Garmin Unit ID / serial number (10-digit; leave default to use synthetic ID)",
        default=str(default_serial),
    ).strip()
    try:
        serial_number = int(serial_str)
    except ValueError as exc:
        console.print("[red]Serial number must be an integer.[/red]")
        raise typer.Exit(code=1) from exc

    lookback_days = typer.prompt("Lookback window (days)", default=existing.lookback_days, type=int)
    poll_minutes = typer.prompt(
        "Background schedule interval (minutes)",
        default=existing.poll_interval_minutes,
        type=int,
    )

    config = AppConfig(
        mywhoosh_email=mw_email.strip(),
        mywhoosh_device_name=existing.mywhoosh_device_name,
        garmin_email=garmin_email.strip(),
        device_preset=preset_choice,
        custom_product_id=custom_product_id,
        custom_device_name=custom_device_name,
        serial_number=serial_number,
        lookback_days=lookback_days,
        poll_interval_minutes=poll_minutes,
        keep_staged_files=existing.keep_staged_files,
        notify_on_sync=existing.notify_on_sync,
    )
    save_config(config, paths)
    store_secret(KEYRING_MYWHOOSH_USER, mw_password)
    store_secret(KEYRING_GARMIN_USER, garmin_password)

    console.print(f"[green]Configuration saved to[/green] {paths.config_file}")
    console.print("Next step: run [bold]mw2gc auth all[/bold] to verify logins and cache tokens.")


@app.command()
def auth(
    target: str = typer.Argument(
        "all",
        help="Target service to authenticate: all, mywhoosh, or garmin",
    ),
) -> None:
    """Authenticate interactively and cache session tokens for MyWhoosh and/or Garmin."""
    target_norm = target.strip().lower()
    if target_norm not in ("all", "mywhoosh", "garmin"):
        console.print("[red]Target must be one of: all, mywhoosh, garmin[/red]")
        raise typer.Exit(code=1)

    paths = _get_paths()
    paths.ensure_dirs()
    config = load_config(paths)
    state_store = StateStore(paths.db_file)

    if target_norm in ("all", "mywhoosh"):
        email = config.mywhoosh_email or typer.prompt("MyWhoosh email")
        password = get_secret(KEYRING_MYWHOOSH_USER, "MW2GC_MYWHOOSH_PASSWORD") or typer.prompt(
            "MyWhoosh password", hide_input=True
        )
        harvester = CloudMyWhooshHarvester(
            session_file=paths.mywhoosh_session_file,
            username=email,
            password=password,
            device_name=config.mywhoosh_device_name,
        )
        try:
            harvester.authenticate_interactive(email, password)
            console.print("[green]MyWhoosh authentication succeeded and session cached.[/green]")
        except MyWhooshHarvesterError as exc:
            console.print(f"[red]MyWhoosh auth error:[/red] {exc}")
            raise typer.Exit(code=1) from exc

    if target_norm in ("all", "garmin"):
        email = config.garmin_email or typer.prompt("Garmin Connect email")
        password = get_secret(KEYRING_GARMIN_USER, "MW2GC_GARMIN_PASSWORD") or typer.prompt(
            "Garmin Connect password", hide_input=True
        )
        uploader = GarminConnectUploader(paths.garmin_token_file)
        try:
            uploader.authenticate_interactive(
                email=email,
                password=password,
                mfa_provider=lambda: typer.prompt("Enter Garmin MFA code"),
            )
            state_store.set_garmin_auth_block(None)
            display_name = uploader.verify_session()
            console.print(
                f"[green]Garmin Connect authenticated ({display_name}) and tokens cached.[/green]"
            )
        except GarminUploaderError as exc:
            console.print(f"[red]Garmin auth error:[/red] {exc}")
            raise typer.Exit(code=1) from exc


@app.command()
def sync(
    dry_run: bool = typer.Option(False, "--dry-run", help="Download and spoof locally without uploading to Garmin."),
    limit: Optional[int] = typer.Option(None, "--limit", min=1, help="Max recent MyWhoosh activities to inspect."),
    force_id: Optional[str] = typer.Option(None, "--force-id", help="Re-process a specific MyWhoosh activity ID."),
    quiet: bool = typer.Option(False, "--quiet", help="Suppress console output (used by Windows Task Scheduler)."),
) -> None:
    """Harvest new MyWhoosh rides, spoof Garmin device FIT metadata, and upload to Garmin Connect."""
    paths = _get_paths()
    _configure_logging(paths, quiet=quiet)
    config = load_config(paths)
    state_store = StateStore(paths.db_file)

    mw_password = get_secret(KEYRING_MYWHOOSH_USER, "MW2GC_MYWHOOSH_PASSWORD")
    harvester = CloudMyWhooshHarvester(
        session_file=paths.mywhoosh_session_file,
        username=config.mywhoosh_email or None,
        password=mw_password,
        device_name=config.mywhoosh_device_name,
    )
    uploader = GarminConnectUploader(paths.garmin_token_file)
    service = SyncService(
        config=config,
        paths=paths,
        state_store=state_store,
        harvester=harvester,
        uploader=uploader,
        notifier=send_windows_toast,
    )

    try:
        summary = service.run_sync(dry_run=dry_run, limit=limit, force_id=force_id)
    except SyncLockError as exc:
        if not quiet:
            console.print(f"[yellow]{exc}[/yellow]")
        raise typer.Exit(code=0) from exc

    if not quiet:
        console.print(
            f"Discovered: {summary.discovered} | "
            f"Uploaded: [green]{summary.uploaded}[/green] | "
            f"Duplicates: {summary.duplicates} | "
            f"Dry-run: {summary.dry_run_spoofed} | "
            f"Skipped: {summary.skipped_already_synced} | "
            f"Failed: [red]{summary.failed}[/red]"
        )
        for warning in summary.warnings:
            console.print(f"[yellow]Warning:[/yellow] {warning}")
        for err in summary.errors:
            console.print(f"[red]Error:[/red] {err}")

    if summary.errors or summary.failed > 0:
        raise typer.Exit(code=1)


@app.command()
def spoof(
    input_file: Path = typer.Argument(..., exists=True, dir_okay=False, help="Path to input .fit file."),
    output_file: Optional[Path] = typer.Option(None, "-o", "--output", help="Output .fit path."),
    device: Optional[str] = typer.Option(None, "--device", help="Device preset override (e.g. edge_1040, vivoactive_4s, custom)."),
    product_id: Optional[int] = typer.Option(None, "--product-id", help="Custom Garmin Product ID (implies --device custom)."),
    serial: Optional[int] = typer.Option(None, "--serial", help="Unit ID / serial number override."),
) -> None:
    """Offline tool: rewrite a .fit file to appear as a Garmin device."""
    paths = _get_paths()
    config = load_config(paths)
    if product_id is not None:
        config.device_preset = "custom"
        config.custom_product_id = product_id
        config.custom_device_name = f"Custom Garmin ({product_id})"
    elif device is not None:
        norm = device.strip().lower()
        if norm not in DEVICE_PRESETS:
            console.print(f"[red]Unknown preset '{device}'. Choose one of: {', '.join(DEVICE_PRESETS.keys())}[/red]")
            raise typer.Exit(code=1)
        config.device_preset = norm
    if serial is not None:
        config.serial_number = serial

    profile = config.build_device_profile()
    out_path = output_file or input_file.with_name(f"{input_file.stem}_{profile.key}.fit")

    try:
        result = spoof_fit_bytes(input_file.read_bytes(), profile)
    except FitSpoofError as exc:
        console.print(f"[red]FIT spoof failed:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    out_path.write_bytes(result.spoofed_bytes)
    console.print(f"[green]Wrote spoofed FIT[/green] ({profile.display_name}, ID {profile.product}) -> {out_path}")
    for warning in result.warnings:
        console.print(f"[yellow]Warning:[/yellow] {warning}")


@app.command()
def inspect(
    fit_file: Path = typer.Argument(..., exists=True, dir_okay=False, help="Path to .fit file to inspect."),
) -> None:
    """Inspect device metadata and telemetry counts inside a .fit file."""
    try:
        summary = inspect_fit_bytes(fit_file.read_bytes())
    except FitSpoofError as exc:
        console.print(f"[red]Inspect failed:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    table = Table(title=f"FIT Summary: {fit_file.name}")
    table.add_column("Field", style="cyan")
    table.add_column("Value")
    table.add_row("Manufacturer", str(summary.manufacturer))
    table.add_row("Product / Garmin Product", f"{summary.product} / {summary.garmin_product}")
    table.add_row("Serial Number (Unit ID)", str(summary.serial_number))
    table.add_row("Software Version", str(summary.software_version))
    table.add_row("Records / HR / Power", f"{summary.record_count} / {summary.hr_sample_count} / {summary.power_sample_count}")
    table.add_row("Session Avg Power / HR", f"{summary.avg_power} W / {summary.avg_heart_rate} bpm")
    console.print(table)


@app.command()
def status(
    limit: int = typer.Option(15, "--limit", min=1, max=100, help="Number of recent activities to show."),
) -> None:
    """Show configuration, token health, scheduler status, and recent sync history."""
    paths = _get_paths()
    config = load_config(paths)
    profile = config.build_device_profile()
    state_store = StateStore(paths.db_file)
    sched = get_windows_schedule_status()

    console.print(f"[bold]Home:[/bold] {paths.home}")
    console.print(f"[bold]Spoof Profile:[/bold] {profile.display_name} (product={profile.product}, serial={profile.serial_number})")
    console.print(f"[bold]MyWhoosh Session:[/bold] {'present' if paths.mywhoosh_session_file.is_file() else 'missing'}")
    console.print(f"[bold]Garmin Tokens:[/bold] {'present' if paths.garmin_token_file.is_file() else 'missing'}")
    console.print(f"[bold]Last Sync:[/bold] {state_store.get_last_sync() or 'never'}")

    block = state_store.get_garmin_auth_block()
    if block:
        console.print(f"[bold red]Garmin Circuit Breaker ACTIVE:[/bold red] {block}")

    sched_text = (
        f"{sched.state} (next: {sched.next_run}, last: {sched.last_run})"
        if sched.installed
        else sched.state
    )
    console.print(f"[bold]Windows Schedule:[/bold] {sched_text}")

    records = state_store.list_recent_activities(limit=limit)
    if not records:
        console.print("[dim]No activities recorded yet.[/dim]")
        return

    table = Table(title="Recent Synced Activities")
    table.add_column("MyWhoosh ID", style="cyan")
    table.add_column("Title")
    table.add_column("Started")
    table.add_column("Status")
    table.add_column("Garmin ID")
    table.add_column("Note")
    for rec in records:
        color = {
            "uploaded": "green",
            "duplicate": "yellow",
            "dry_run": "blue",
            "failed": "red",
        }.get(rec.status, "white")
        table.add_row(
            rec.mywhoosh_id,
            rec.title,
            rec.started_at[:19],
            f"[{color}]{rec.status}[/{color}]",
            rec.garmin_activity_id or "-",
            (rec.error_message or "")[:50],
        )
    console.print(table)


@schedule_app.command("install")
def schedule_install(
    interval: Optional[int] = typer.Option(None, "--interval", min=5, max=1439, help="Run interval in minutes."),
) -> None:
    """Install or update the Windows Task Scheduler background sync task."""
    paths = _get_paths()
    config = load_config(paths)
    minutes = interval if interval is not None else config.poll_interval_minutes
    try:
        msg = install_windows_schedule(minutes)
        console.print(f"[green]{msg}[/green]")
    except Exception as exc:
        console.print(f"[red]Failed to install schedule:[/red] {exc}")
        raise typer.Exit(code=1) from exc


@schedule_app.command("remove")
def schedule_remove() -> None:
    """Remove the Windows Task Scheduler background sync task."""
    try:
        msg = remove_windows_schedule()
        console.print(f"[green]{msg}[/green]")
    except Exception as exc:
        console.print(f"[red]Failed to remove schedule:[/red] {exc}")
        raise typer.Exit(code=1) from exc


@schedule_app.command("status")
def schedule_status() -> None:
    """Show the status of the Windows Task Scheduler background sync task."""
    sched = get_windows_schedule_status()
    console.print(f"Installed: {sched.installed} | State: {sched.state}")
    if sched.next_run:
        console.print(f"Next Run: {sched.next_run}")
    if sched.last_run:
        console.print(f"Last Run: {sched.last_run}")
    if sched.detail:
        console.print(f"Detail: {sched.detail}")


if __name__ == "__main__":
    app()
