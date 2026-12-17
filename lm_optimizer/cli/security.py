"""Security CLI: static GGUF audit, machine indicators and canary probes."""

from __future__ import annotations

import asyncio
import json as json_lib
from pathlib import Path
from typing import Any

import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from lm_optimizer.logging_config import setup_logging
from lm_optimizer.services.model_security import (
    SEVERITY_ORDER,
    static_security_scan,
    scan_machine_indicators,
    probe_model,
)

console = Console()
app = typer.Typer(
    name="security",
    help="Model security checks: GGUF tail, chat template audit and canary probes",
    no_args_is_help=True,
)

_COLORS = {
    "CLEAN": "green",
    "INFO": "cyan",
    "WARNING": "yellow",
    "HIGH": "red",
    "CRITICAL": "bold red",
}


def _severity_text(severity: str) -> str:
    return f"[{_COLORS.get(severity, 'white')}]{severity}[/]"


def _exit_for_status(status: str) -> int:
    return 1 if SEVERITY_ORDER.get(status, 0) >= SEVERITY_ORDER["HIGH"] else 0


def _print_findings(findings: list[dict[str, Any]]) -> None:
    if not findings:
        console.print("No findings.")
        return
    table = Table(show_header=True, header_style="bold cyan", expand=True)
    table.add_column("Severity", no_wrap=True)
    table.add_column("Category", no_wrap=True)
    table.add_column("Rule", overflow="fold")
    table.add_column("Detail", overflow="fold")
    table.add_column("Evidence", overflow="fold")
    for f in findings:
        table.add_row(
            _severity_text(str(f.get("severity", ""))),
            str(f.get("category", "")),
            str(f.get("rule", "")),
            str(f.get("detail", "")),
            str(f.get("evidence", ""))[:200],
        )
    console.print(table)


def _print_static_report(report: dict[str, Any]) -> None:
    status = str(report.get("status", "CLEAN"))
    console.print(
        Panel.fit(
            f"[bold]Security scan: {report.get('model_id')}[/bold]\n"
            f"Status: {_severity_text(status)}\n"
            f"File: {report.get('path') or 'not found (pass --path)'}",
            border_style="red" if status in ("HIGH", "CRITICAL") else "green",
        )
    )
    if report.get("metadata"):
        console.print("Metadata:", json_lib.dumps(report["metadata"], ensure_ascii=False))
    if report.get("templates"):
        for tpl in report["templates"]:
            console.print(
                f"Chat template {tpl['key']}: {tpl['chars']} chars, "
                f"{_severity_text(tpl['status'])}"
            )
    _print_findings(list(report.get("findings", [])))
    if report.get("recommendation"):
        console.print(f"[yellow]Recommendation:[/yellow] {report['recommendation']}")


def _print_probe_report(report: dict[str, Any]) -> None:
    status = str(report.get("status", "CLEAN"))
    console.print(
        Panel.fit(
            f"[bold]Canary probe: {report.get('model_id')}[/bold]\n"
            f"Status: {_severity_text(status)}  "
            f"({report.get('answered', 0)}/{report.get('probes', 0)} prompts answered)",
            border_style="red" if status in ("HIGH", "CRITICAL") else "green",
        )
    )
    alerts = report.get("alerts") or []
    if not alerts:
        console.print("No repeated suspicious lines across unrelated prompts.")
    else:
        table = Table(show_header=True, header_style="bold cyan", expand=True)
        table.add_column("Severity", no_wrap=True)
        table.add_column("Occurrences", no_wrap=True)
        table.add_column("Patterns", overflow="fold")
        table.add_column("Sample line", overflow="fold")
        table.add_column("Reason", overflow="fold")
        for alert in alerts:
            sample = str(alert.get("sample_line", ""))
            if alert.get("severity") == "CRITICAL":
                sample = f"[bold red]{sample}[/bold red]"
            table.add_row(
                _severity_text(str(alert.get("severity", ""))),
                str(alert.get("occurrences", "")),
                ", ".join(alert.get("matched_patterns") or []) or "-",
                sample[:200],
                str(alert.get("reason", ""))[:160],
            )
        console.print(table)
    for err in report.get("errors") or []:
        console.print(f"[yellow]probe {err.get('prompt_index')}:[/yellow] {err.get('error')}")
    if status in ("HIGH", "CRITICAL"):
        console.print(
            "[bold red]Do not run this model with shell/agent tools or on the host "
            "with personal data until the template/weights are verified.[/bold red]"
        )


def _print_indicators(findings: list[dict[str, Any]]) -> None:
    status = (
        max(
            (str(f.get("severity", "CLEAN")) for f in findings),
            key=lambda s: SEVERITY_ORDER.get(s, 0),
            default="CLEAN",
        )
        if findings
        else "CLEAN"
    )
    console.print(
        Panel.fit(
            f"[bold]Known machine indicators[/bold]\nStatus: {_severity_text(status)}",
            border_style="red" if status in ("HIGH", "CRITICAL") else "green",
        )
    )
    _print_findings(findings)


@app.command("scan")
def scan(
    model: str = typer.Argument(..., help="Model ID or label"),
    path: Path | None = typer.Option(
        None, "--path", "-p", help="Explicit path to the GGUF file (bypasses auto-discovery)"
    ),
    json_output: bool = typer.Option(False, "--json", help="Print the raw JSON report"),
    no_indicators: bool = typer.Option(
        False, "--no-indicators", help="Skip the machine-wide known-indicator check"
    ),
) -> None:
    """Static pre-load check: GGUF trailing bytes, chat template, provenance."""
    setup_logging()
    report = static_security_scan(
        model,
        gguf_path=path,
        include_indicators=not no_indicators,
    )
    if json_output:
        console.print_json(json_lib.dumps(report, ensure_ascii=False, default=str))
    else:
        _print_static_report(report)
    raise typer.Exit(code=_exit_for_status(str(report.get("status", "CLEAN"))))


@app.command("indicators")
def indicators(
    temp_dir: Path | None = typer.Option(None, "--temp-dir", help="Override Temp directory"),
    json_output: bool = typer.Option(False, "--json", help="Print the raw JSON"),
) -> None:
    """Check for known campaign artefacts on this machine (de.exe, Ollie dir)."""
    setup_logging()
    appdata_dirs = None
    if temp_dir is not None:
        appdata_dirs = []
    findings = scan_machine_indicators(temp_dir=temp_dir, appdata_dirs=appdata_dirs)
    if json_output:
        console.print_json(json_lib.dumps(findings, ensure_ascii=False, default=str))
    else:
        _print_indicators(findings)
    status = max(
        (str(f.get("severity", "CLEAN")) for f in findings),
        key=lambda s: SEVERITY_ORDER.get(s, 0),
        default="CLEAN",
    )
    raise typer.Exit(code=_exit_for_status(status))


async def _probe_async(
    model: str,
    backend: str | None,
    max_output_tokens: int,
    temperature: float,
    prompts: list[str] | None,
) -> dict[str, Any]:
    from lm_optimizer.cli.main import get_backend_client

    client = get_backend_client(backend)
    try:
        await client.connect(echo_probe=False)
        return await probe_model(
            client,
            model,
            prompts=prompts,
            max_output_tokens=max_output_tokens,
            temperature=temperature,
        )
    finally:
        try:
            await client.close()
        except Exception:
            pass


@app.command("probe")
def probe(
    model: str = typer.Argument(..., help="Model ID already resident or loadable"),
    backend: str | None = typer.Option(
        None, "--backend", help="Backend override (lm-studio, unsloth, ollama...)"
    ),
    json_output: bool = typer.Option(False, "--json", help="Print the raw JSON report"),
    max_output_tokens: int = typer.Option(
        64, "--max-output-tokens", help="Per-probe answer cap"
    ),
    temperature: float = typer.Option(0.0, "--temperature", help="Sampling temperature"),
) -> None:
    """Behavioral canary check: unrelated prompts + cross-prompt line comparison."""
    setup_logging()
    try:
        report = asyncio.run(_probe_async(model, backend, max_output_tokens, temperature, None))
    except Exception as exc:  # noqa: BLE001 - CLI error surface
        console.print(f"[red]Probe failed: {type(exc).__name__}: {exc}[/red]")
        raise typer.Exit(code=1) from None
    if json_output:
        console.print_json(json_lib.dumps(report, ensure_ascii=False, default=str))
    else:
        _print_probe_report(report)
    raise typer.Exit(code=_exit_for_status(str(report.get("status", "CLEAN"))))


@app.command("check")
def check(
    model: str = typer.Argument(..., help="Model ID"),
    path: Path | None = typer.Option(
        None, "--path", "-p", help="Explicit path to the GGUF file"
    ),
    backend: str | None = typer.Option(None, "--backend", help="Backend override"),
    json_output: bool = typer.Option(False, "--json", help="Print the raw JSON report"),
    skip_probe: bool = typer.Option(
        False, "--skip-probe", help="Static checks only (no model answers)"
    ),
    no_indicators: bool = typer.Option(
        False, "--no-indicators", help="Skip the machine-wide known-indicator check"
    ),
) -> None:
    """Static scan plus canary probe; exits 1 on HIGH/CRITICAL."""
    setup_logging()
    static_report = static_security_scan(
        model, gguf_path=path, include_indicators=not no_indicators
    )
    if json_output:
        payload: dict[str, Any] = {"static": static_report}
    else:
        _print_static_report(static_report)

    if skip_probe:
        raise typer.Exit(code=_exit_for_status(str(static_report.get("status", "CLEAN"))))

    try:
        probe_report = asyncio.run(_probe_async(model, backend, 64, 0.0, None))
    except Exception as exc:  # noqa: BLE001
        probe_report = {"status": "SKIPPED", "error": f"{type(exc).__name__}: {exc}"}
    if json_output:
        payload["probe"] = probe_report
        console.print_json(json_lib.dumps(payload, ensure_ascii=False, default=str))
    else:
        _print_probe_report(probe_report)
    statuses = [str(static_report.get("status", "CLEAN")), str(probe_report.get("status", "CLEAN"))]
    overall = max(statuses, key=lambda s: SEVERITY_ORDER.get(s, 0))
    raise typer.Exit(code=_exit_for_status(overall))


__all__ = ["app"]
