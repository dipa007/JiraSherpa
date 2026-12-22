from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Literal

import typer
from rich.console import Console
from rich.table import Table

from jira_sherpa.config import AppSettings
from jira_sherpa.integrations.jira.mock import MockJiraGateway
from jira_sherpa.observability.logging import configure_logging

app = typer.Typer(name="jsherpa", help="Jira Sherpa — Controlled AI Agile Operations Co-Pilot")
console = Console()

@app.callback()
def main() -> None:
    """Jira Sherpa — Controlled AI Agile Operations Co-Pilot."""

@app.command()
def doctor(
    mock: bool = typer.Option(False, "--mock", help="Run against deterministic mock adapter"),
    output_format: Literal["text", "json"] = typer.Option("text", "--format", help="Output format"),
) -> None:
    """Validate configuration, redact secrets, and verify MCP/Jira capabilities."""
    settings = AppSettings()
    configure_logging(settings.app_log_level)

    run_id = f"run_{uuid.uuid4().hex[:8]}"
    issues: list[str] = []

    if not mock:
        if not settings.jira_site_url:
            issues.append("JIRA_SITE_URL is not configured.")
        if not settings.mcp_server_command:
            issues.append("MCP_SERVER_COMMAND is not configured.")

    if settings.write_mode_enabled and not settings.approval_secret:
        issues.append("WRITE_MODE_ENABLED=true requires APPROVAL_SECRET to be set.")

    capabilities = MockJiraGateway().discover_capabilities() if mock else None
    status = "success" if not issues else "failed"

    payload = {
        "schema_version": "0.1.0",
        "run_id": run_id,
        "workflow": "doctor",
        "status": status,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "mode": "mock" if mock else "live",
        "config": settings.redacted_summary(),
        "capabilities": capabilities.model_dump(mode="json") if capabilities else None,
        "issues": issues,
    }

    if output_format == "json":
        typer.echo(json.dumps(payload, indent=2))
    else:
        table = Table(title=f"Jira Sherpa Doctor ({payload['mode'].upper()} mode)")
        table.add_column("Check", style="cyan")
        table.add_column("Value")
        for k, v in settings.redacted_summary().items():
            table.add_row(k, str(v))
        console.print(table)

        if capabilities:
            console.print(
                f"[green]MCP Connected:[/green] {capabilities.provider} "
                f"({len(capabilities.discovered_tools)} tools discovered)"
            )
        if issues:
            for item in issues:
                console.print(f"[red]ERROR:[/red] {item}")

    if issues:
        raise typer.Exit(code=2)