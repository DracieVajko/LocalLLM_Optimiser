"""CLI commands: list, install, update and locate external components."""

from __future__ import annotations

import time

import typer
from rich.console import Console
from rich.table import Table

from lm_optimizer.services import components

app = typer.Typer(help="Find, install and update Blender, CAD tools and model servers.")
console = Console()


@app.command("list")
def list_command(
    check: bool = typer.Option(False, "--check", help="Also look for newer versions online."),
) -> None:
    """Show which components are installed and where."""
    data = components.check_updates() if check else components.list_components()
    table = Table("ID", "Name", "Status", "Version", "Latest")
    table.add_column("Path", overflow="fold")
    for item in data["components"]:
        status = "installed" if item["installed"] else "not found"
        if item["update_available"]:
            status = "update available"
        table.add_row(
            item["id"], item["name"], status, item["version"], item["latest"], item["path"]
        )
    console.print(table)


def _run(component_id: str, action: str) -> None:
    try:
        components.start_job(component_id, action)
    except components.ComponentError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(1) from None
    with console.status(f"{action.capitalize()} {component_id}..."):
        while (job := components.current_job()) and job["status"] == "running":
            time.sleep(0.5)
    if job and job["status"] == "completed":
        console.print(f"[green]{job['message']}[/green]")
        return
    if job:
        console.print(job["log"], markup=False)
        console.print(f"[red]{job['message']}[/red]")
    raise typer.Exit(1)


@app.command()
def install(component_id: str) -> None:
    """Install one component (accepts its publisher's licence)."""
    _run(component_id, "install")


@app.command()
def update(component_id: str) -> None:
    """Update one component (accepts its publisher's licence)."""
    _run(component_id, "update")


@app.command("path")
def path_command(
    component_id: str,
    path: str = typer.Argument("", help="Full path; leave empty to find it automatically."),
) -> None:
    """Choose which program file to use."""
    try:
        components.set_custom_path(component_id, path)
    except components.ComponentError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(1) from None
    console.print("[green]Path saved.[/green]" if path else "[green]Finding it automatically.[/green]")
