"""CLI command: check GitHub for a newer version."""

from __future__ import annotations

import typer
from rich.console import Console

from lm_optimizer.services.updater import apply_update, check_update

console = Console()


def update(
    apply: bool = typer.Option(False, "--apply", help="Show how to install the update."),
    target: str | None = typer.Option(None, "--target", help="Project folder of a source copy."),
) -> None:
    """Check GitHub for a newer version of LLMOptimiser."""
    info = check_update()
    console.print(f"Current version: [bold]{info.current}[/bold]")
    if info.error:
        console.print(f"[red]Error: {info.error}[/red]")
        return
    console.print(f"Latest version:  [bold]{info.latest or 'unknown'}[/bold] ({info.source})")
    if not info.update_available:
        console.print("[green]You are up to date.[/green]")
        return
    console.print(f"[yellow]UPDATE AVAILABLE: {info.current} -> {info.latest}[/yellow]")
    console.print(f"URL: {info.url}")
    if apply:
        console.print(apply_update(target_dir=target)["reason"])
