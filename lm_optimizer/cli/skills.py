"""CLI commands: browse and read the bundled CAD / 3D modeling skills."""

from __future__ import annotations

import typer
from rich.console import Console
from rich.table import Table

from lm_optimizer.services.skills import (
    catalog,
    get_skill,
    list_skills,
    read_skill,
    search_skills,
)

console = Console()

skills_app = typer.Typer(
    name="skills",
    help="CAD and 3D modeling agent skills (list, search, show).",
    no_args_is_help=True,
)


def _print_root() -> None:
    data = catalog()
    counts = ", ".join(f"{name}={count}" for name, count in data["by_category"].items())
    console.print(
        f"[bold]{data['count']} skills[/bold] in {data['skills_dir']}"
        + (f" ({counts})" if counts else "")
    )


@skills_app.command("list")
def list_command(
    category: str = typer.Option("", "--category", "-c", help="Filter by category."),
    limit: int = typer.Option(0, "--limit", "-l", help="Maximum rows (0 = all)."),
) -> None:
    """List every bundled CAD / 3D modeling skill."""
    items = list_skills()
    if category:
        items = [item for item in items if item.category == category]
    if limit > 0:
        items = items[:limit]
    _print_root()
    table = Table(show_lines=False)
    table.add_column("Id", style="cyan", no_wrap=True)
    table.add_column("Description")
    for skill in items:
        desc = " ".join(skill.description.split())
        if len(desc) > 120:
            desc = desc[:117] + "..."
        table.add_row(skill.id, desc)
    console.print(table)


@skills_app.command("search")
def search_command(
    query: str = typer.Argument("", help="Words to match in id/name/description."),
    limit: int = typer.Option(20, "--limit", "-l", help="Maximum results."),
) -> None:
    """Search skills by keyword."""
    items = search_skills(query, limit=limit)
    if not items:
        console.print(f"[yellow]No skills match {query!r}.[/yellow]")
        raise typer.Exit(1)
    table = Table()
    table.add_column("Id", style="cyan", no_wrap=True)
    table.add_column("Description")
    for skill in items:
        desc = " ".join(skill.description.split())
        if len(desc) > 140:
            desc = desc[:137] + "..."
        table.add_row(skill.id, desc)
    console.print(table)


@skills_app.command("show")
def show_command(
    skill_id: str = typer.Argument(..., help="Skill id, for example cad/cad."),
    max_chars: int = typer.Option(
        20000, "--max-chars", help="Truncate after this many characters (0 = no limit)."
    ),
) -> None:
    """Print a skill's SKILL.md and its bundled files."""
    skill = get_skill(skill_id)
    if skill is None:
        available = ", ".join(item.id for item in list_skills()[:20])
        console.print(f"[red]Unknown skill {skill_id!r}.[/red] Try: {available or '(none)'}")
        raise typer.Exit(1)
    console.print(f"[bold cyan]{skill.id}[/bold cyan] — {skill.description}")
    if skill.license or skill.source:
        console.print(f"[dim]licence={skill.license or '?'} source={skill.source or '?'}[/dim]")
    console.print()
    console.print(read_skill(skill.id, max_chars=max_chars))
