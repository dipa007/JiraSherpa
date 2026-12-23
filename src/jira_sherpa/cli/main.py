from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Literal

import os
import os
import shlex
import shutil

import secrets
from pathlib import Path
from jira_sherpa.persistence.repositories.team_config import TeamConfigRepository

import typer
from rich.console import Console
from rich.table import Table

from jira_sherpa.config import AppSettings
from jira_sherpa.integrations.jira.mock import MockJiraGateway
from jira_sherpa.integrations.jira.mcp_adapter import MCPJiraGateway
from jira_sherpa.integrations.mcp.client import MCPStdioClient
from jira_sherpa.observability.logging import configure_logging
from jira_sherpa.application.workflows.models import WorkflowRequest, WorkflowResult
from jira_sherpa.application.workflows.runner import WorkflowRunner
from jira_sherpa.governance.executor import MutationExecutor, StaleStateError
from jira_sherpa.governance.service import GovernanceError, GovernanceService
from jira_sherpa.persistence.sqlite_store import GovernanceStore
from rich.panel import Panel
from jira_sherpa.ai.factory import build_llm_adapter
from jira_sherpa.ai.providers.base import LLMAdapter
from jira_sherpa.ai.router import IntentRouter
from jira_sherpa.persistence.user_config import UserConfig, UserConfigStore

from jira_sherpa.integrations.jira.base import JiraGateway


def _build_gateway(settings: AppSettings, mock: bool) -> JiraGateway:
    if mock:
        return MockJiraGateway()
    if not settings.mcp_server_command or not settings.jira_site_url:
        console.print("[red]ERROR:[/red] Live mode requires JIRA_SITE_URL and MCP_SERVER_COMMAND in .env (or pass --mock).")
        raise typer.Exit(code=3)
    mcp_env = {
        "JIRA_URL": settings.jira_site_url,
        "JIRA_USERNAME": settings.jira_username or "",
        "JIRA_API_TOKEN": settings.jira_api_token.get_secret_value()
        if settings.jira_api_token
        else "",
    }
    return MCPJiraGateway(MCPStdioClient(settings.mcp_server_command, env_overrides=mcp_env))

def _build_llm(settings: AppSettings, mock: bool) -> LLMAdapter:
    try:
        return build_llm_adapter(
            provider=settings.llm_provider,
            api_key=settings.llm_api_key.get_secret_value() if settings.llm_api_key else None,
            base_url=settings.llm_base_url,
            model=settings.llm_model,
            mock=mock,
        )
    except ValueError as exc:
        console.print(f"[red]LLM CONFIG ERROR:[/red] {exc}")
        raise typer.Exit(code=2)

def _resolve_project(project: str | None, settings: AppSettings, mock: bool) -> str:
    if project:
        return project
    if settings.default_project:
        return settings.default_project
    if mock:
        return "PROJ"
    console.print(
        "[red]PROJECT REQUIRED:[/red] Pass [bold]--project <KEY>[/bold] or set a default project via [bold]jsherpa start[/bold]."
    )
    raise typer.Exit(code=2)




def _run_workflow_cli(
    req: WorkflowRequest,
    config: Path | None,
    mock: bool,
    output_format: Literal["text", "json"],
) -> None:
    settings = AppSettings()
    gateway = _build_gateway(settings, mock)
    llm = _build_llm(settings, mock)
    team_path = settings.resolve_team_config(req.project_key, config)

    runner = WorkflowRunner(gateway=gateway, team_repo=TeamConfigRepository(team_path), llm=llm)
    result: WorkflowResult = runner.run(req)

    saved_ids: list[str] = []
    if result.proposals:
        _, gov = _get_governance_stack(settings)
        for prop in result.proposals:
            saved = gov.create_proposal(
                run_id=result.run_id,
                correlation_id=result.correlation_id,
                target_issue_key=prop.target_issue_key,
                from_account_id=prop.from_account_id,
                to_account_id=prop.to_account_id,
                expected_state={"assignee_account_id": prop.from_account_id},
            )
            saved_ids.append(saved.id)

    if output_format == "json":
        typer.echo(result.model_dump_json(indent=2))
    else:
        console.print(f"[bold cyan]{result.workflow}[/bold cyan] ({result.status}) — {result.summary}")
        if result.ai_analysis:
            console.print(Panel(result.ai_analysis, title=f"AI Analysis ({settings.llm_provider if not mock else 'mock'})", border_style="green"))
        if result.findings:
            console.print(f"Findings: {len(result.findings)}")
            for item in result.findings[:10]:
                console.print(f"  • {item}")
        if result.proposals:
            console.print(f"[yellow]Proposals (DRY-RUN, saved to DB):[/yellow] {len(result.proposals)}")
            for prop, pid in zip(result.proposals, saved_ids):
                console.print(
                    f"  → [bold]{pid}[/bold] | {prop.target_issue_key}: {prop.from_account_id} -> {prop.to_account_id} ({prop.reason})"
                )
        for caveat in result.caveats:
            console.print(f"[dim]Caveat: {caveat}[/dim]")

    if result.status == "failed":
        raise typer.Exit(code=1)

app = typer.Typer(name="jsherpa", help="Jira Sherpa — Controlled AI Agile Operations Co-Pilot")
console = Console()


proposals_app = typer.Typer(help="Inspect, approve, and apply gated action proposals.")
app.add_typer(proposals_app, name="proposals")


def _get_governance_stack(settings: AppSettings) -> tuple[GovernanceStore, GovernanceService]:
    db_file = Path(settings.jsherpa_db_url.replace("sqlite:///", ""))
    store = GovernanceStore(db_file)
    secret = settings.approval_secret.get_secret_value() if settings.approval_secret else None
    gov = GovernanceService(store=store, approval_secret=secret, authorized_approvers=settings.approver_allowlist())
    return store, gov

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
            issues.append("JIRA_SITE_URL is not configured. Run `jsherpa start` to configure in your browser.")
        if not settings.mcp_server_command:
            issues.append("MCP_SERVER_COMMAND is not configured. Run `jsherpa start` to configure in your browser.")
        else:
            executable = shlex.split(settings.mcp_server_command, posix=os.name != "nt")[0].strip('"')
            if not shutil.which(executable):
                issues.append(
                    f"MCP executable '{executable}' not found on PATH. Install uv (https://docs.astral.sh/uv/) or update the MCP command in Setup."
                )

    if settings.write_mode_enabled and not settings.approval_secret:
        issues.append("WRITE_MODE_ENABLED=true requires APPROVAL_SECRET to be set.")

    if mock:
        capabilities = MockJiraGateway().discover_capabilities()
    elif not issues and settings.mcp_server_command:
        mcp_env = {
            "JIRA_URL": settings.jira_site_url or "",
            "JIRA_USERNAME": settings.jira_username or "",
            "JIRA_API_TOKEN": settings.jira_api_token.get_secret_value()
            if settings.jira_api_token
            else "",
        }
        mcp_client = MCPStdioClient(settings.mcp_server_command, env_overrides=mcp_env)
        capabilities = MCPJiraGateway(mcp_client).discover_capabilities()
        if not capabilities.connected:
            issues.append(f"MCP connection failed: {capabilities.missing_capabilities}")
    else:
        capabilities = None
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


@app.command()
def setup(
    env_path: Path = typer.Option(Path(".env"), "--env-path", help="Target .env file path"),
) -> None:
    """Guided interactive setup for Jira, MCP, LLM, and approval secrets."""
    jira_url = typer.prompt("Jira site URL (leave blank for mock-only)", default="")
    mcp_cmd = typer.prompt("MCP server command (leave blank for mock-only)", default="")
    llm_provider = typer.prompt("LLM provider (mock/openai/deepseek/groq)", default="mock")
    llm_key = typer.prompt("LLM API key (leave blank if using mock)", default="", hide_input=True)
    approver_id = typer.prompt("Your authorized approver ID (e.g. Jira Account ID)", default="local-lead")

    approval_secret = secrets.token_hex(32)
    content = (
        f"APP_ENV=development\n"
        f"APP_LOG_LEVEL=INFO\n"
        f"JSHERPA_TEAM_CONFIG=./config/team.yaml\n"
        f"JSHERPA_DB_URL=sqlite:///./data/jira_sherpa.db\n"
        f"JIRA_SITE_URL={jira_url}\n"
        f"MCP_SERVER_COMMAND={mcp_cmd}\n"
        f"LLM_PROVIDER={llm_provider}\n"
        f"LLM_API_KEY={llm_key}\n"
        f"APPROVAL_SECRET={approval_secret}\n"
        f"AUTHORIZED_APPROVERS={approver_id}\n"
        f"WRITE_MODE_ENABLED=false\n"
    )
    env_path.write_text(content, encoding="utf-8")
    console.print(f"[green]Saved configuration to {env_path}[/green] (WRITE_MODE_ENABLED=false).")
    console.print("Next: run [bold]jsherpa doctor --mock[/bold] or [bold]jsherpa init --project PROJ --mock[/bold].")


@app.command()
def init(
    project: str | None = typer.Option(None, "--project", help="Jira project key (defaults to saved project)"),
    config: Path | None = typer.Option(None, "--config", help="Team YAML path"),
    sync: bool = typer.Option(False, "--sync", help="Merge new Jira users without overwriting skills/WIP"),
    mock: bool = typer.Option(False, "--mock", help="Use deterministic mock Jira data"),
) -> None:
    """Auto-generate or sync team policy from Jira project users."""
    settings = AppSettings()
    resolved_project = _resolve_project(project, settings, mock)
    gateway = _build_gateway(settings, mock)
    team_path = settings.resolve_team_config(resolved_project, config)

    users = gateway.list_project_users(resolved_project)
    repo = TeamConfigRepository(team_path)
    policy = repo.build_or_sync_from_users(project_key=resolved_project, users=users, sync=sync)
    saved_path = repo.save_policy(policy)

    console.print(
        f"[green]Initialized team policy:[/green] {saved_path} "
        f"({len(policy.members)} members synced for {resolved_project})"
    )



@app.command("shape-sprint")
def shape_sprint(
    project: str | None = typer.Option(None, "--project"),
    sprint: int | None = typer.Option(None, "--sprint"),
    config: Path | None = typer.Option(None, "--config"),
    output_format: Literal["text", "json"] = typer.Option("text", "--format"),
    mock: bool = typer.Option(False, "--mock"),
) -> None:
    resolved_project = _resolve_project(project, AppSettings(), mock)
    _run_workflow_cli(WorkflowRequest(workflow="shape-sprint", project_key=resolved_project, sprint_id=sprint), config, mock, output_format)


@app.command("triage-queue")
def triage_queue(
    project: str | None = typer.Option(None, "--project"),
    config: Path | None = typer.Option(None, "--config"),
    output_format: Literal["text", "json"] = typer.Option("text", "--format"),
    mock: bool = typer.Option(False, "--mock"),
) -> None:
    resolved_project = _resolve_project(project, AppSettings(), mock)
    _run_workflow_cli(WorkflowRequest(workflow="triage-queue", project_key=resolved_project), config, mock, output_format)


@app.command("suggest-owner")
def suggest_owner(
    issue: str = typer.Option(..., "--issue"),
    project: str | None = typer.Option(None, "--project"),
    config: Path | None = typer.Option(None, "--config"),
    output_format: Literal["text", "json"] = typer.Option("text", "--format"),
    mock: bool = typer.Option(False, "--mock"),
) -> None:
    resolved_project = _resolve_project(project, AppSettings(), mock)
    _run_workflow_cli(WorkflowRequest(workflow="suggest-owner", project_key=resolved_project, issue_key=issue), config, mock, output_format)


@app.command("balance-load")
def balance_load(
    project: str | None = typer.Option(None, "--project"),
    sprint: int | None = typer.Option(None, "--sprint"),
    dry_run: bool = typer.Option(True, "--dry-run/--no-dry-run"),
    config: Path | None = typer.Option(None, "--config"),
    output_format: Literal["text", "json"] = typer.Option("text", "--format"),
    mock: bool = typer.Option(False, "--mock"),
) -> None:
    resolved_project = _resolve_project(project, AppSettings(), mock)
    _run_workflow_cli(WorkflowRequest(workflow="balance-load", project_key=resolved_project, sprint_id=sprint, dry_run=dry_run), config, mock, output_format)


@app.command("inspect-sprint")
def inspect_sprint(
    project: str | None = typer.Option(None, "--project"),
    sprint: int | None = typer.Option(None, "--sprint"),
    config: Path | None = typer.Option(None, "--config"),
    output_format: Literal["text", "json"] = typer.Option("text", "--format"),
    mock: bool = typer.Option(False, "--mock"),
) -> None:
    resolved_project = _resolve_project(project, AppSettings(), mock)
    _run_workflow_cli(WorkflowRequest(workflow="inspect-sprint", project_key=resolved_project, sprint_id=sprint), config, mock, output_format)


@app.command("surface-risk")
def surface_risk(
    project: str | None = typer.Option(None, "--project"),
    sprint: int | None = typer.Option(None, "--sprint"),
    config: Path | None = typer.Option(None, "--config"),
    output_format: Literal["text", "json"] = typer.Option("text", "--format"),
    mock: bool = typer.Option(False, "--mock"),
) -> None:
    resolved_project = _resolve_project(project, AppSettings(), mock)
    _run_workflow_cli(WorkflowRequest(workflow="surface-risk", project_key=resolved_project, sprint_id=sprint), config, mock, output_format)


@app.command("progress-pulse")
def progress_pulse(
    project: str | None = typer.Option(None, "--project"),
    since: str | None = typer.Option(None, "--since"),
    config: Path | None = typer.Option(None, "--config"),
    output_format: Literal["text", "json"] = typer.Option("text", "--format"),
    mock: bool = typer.Option(False, "--mock"),
) -> None:
    resolved_project = _resolve_project(project, AppSettings(), mock)
    _run_workflow_cli(WorkflowRequest(workflow="progress-pulse", project_key=resolved_project, since=since), config, mock, output_format)


@app.command("standup-brief")
def standup_brief(
    project: str | None = typer.Option(None, "--project"),
    target_date: str | None = typer.Option(None, "--date"),
    config: Path | None = typer.Option(None, "--config"),
    output_format: Literal["text", "json"] = typer.Option("text", "--format"),
    mock: bool = typer.Option(False, "--mock"),
) -> None:
    resolved_project = _resolve_project(project, AppSettings(), mock)
    _run_workflow_cli(WorkflowRequest(workflow="standup-brief", project_key=resolved_project, target_date=target_date), config, mock, output_format)


@app.command("retro-notes")
def retro_notes(
    project: str | None = typer.Option(None, "--project"),
    sprint: int | None = typer.Option(None, "--sprint"),
    config: Path | None = typer.Option(None, "--config"),
    output_format: Literal["text", "json"] = typer.Option("text", "--format"),
    mock: bool = typer.Option(False, "--mock"),
) -> None:
    resolved_project = _resolve_project(project, AppSettings(), mock)
    _run_workflow_cli(WorkflowRequest(workflow="retro-notes", project_key=resolved_project, sprint_id=sprint), config, mock, output_format)


@proposals_app.command("show")
def proposals_show(proposal_id: str = typer.Argument(..., help="Proposal ID")) -> None:
    """Display exact target, payload digest, expected pre-state, and status."""
    settings = AppSettings()
    store, _ = _get_governance_stack(settings)
    prop = store.get_proposal(proposal_id)
    if not prop:
        console.print(f"[red]Proposal '{proposal_id}' not found.[/red]")
        raise typer.Exit(code=1)
    typer.echo(prop.model_dump_json(indent=2))


@proposals_app.command("approve")
def proposals_approve(
    proposal_id: str = typer.Argument(..., help="Proposal ID"),
    approver: str = typer.Option(..., "--approver", help="Authenticated approver ID"),
) -> None:
    """Cryptographically approve a pending proposal."""
    settings = AppSettings()
    _, gov = _get_governance_stack(settings)
    try:
        record = gov.approve_proposal(proposal_id, approver_id=approver, correlation_id=f"corr_{uuid.uuid4().hex[:8]}")
    except GovernanceError as exc:
        console.print(f"[red]APPROVAL DENIED:[/red] {exc}")
        raise typer.Exit(code=4)
    console.print(f"[green]Approved[/green] {proposal_id} (approval_id={record.id}, expires={record.expires_at.isoformat()})")


@proposals_app.command("apply")
def proposals_apply(
    proposal_id: str = typer.Argument(..., help="Proposal ID"),
    project: str | None = typer.Option(None, "--project"),
    config: Path | None = typer.Option(None, "--config"),
    mock: bool = typer.Option(False, "--mock"),
) -> None:
    """Verify approval, revalidate live Jira state, and execute the approved assignment."""
    settings = AppSettings()
    resolved_project = _resolve_project(project, settings, mock)
    gateway = _build_gateway(settings, mock)
    store, gov = _get_governance_stack(settings)
    team_path = settings.resolve_team_config(resolved_project, config)
    policy, _ = TeamConfigRepository(team_path).get_policy(resolved_project)
    executor = MutationExecutor(
        gateway=gateway,
        store=store,
        governance=gov,
        write_mode_enabled=settings.write_mode_enabled,
    )
    try:
        outcome = executor.apply(proposal_id, policy=policy, correlation_id=f"corr_{uuid.uuid4().hex[:8]}")
    except GovernanceError as exc:
        console.print(f"[red]AUTHORIZATION / APPROVAL DENIED:[/red] {exc}")
        raise typer.Exit(code=4)
    except StaleStateError as exc:
        console.print(f"[yellow]STALE STATE / POLICY BLOCKED:[/yellow] {exc}")
        raise typer.Exit(code=5)

    console.print(
        f"[green]EXECUTED:[/green] {outcome.proposal.target_issue_key} -> "
        f"{outcome.proposal.to_account_id} (status={outcome.proposal.status})"
    )

@app.command("audit")
def audit_log(
    proposal_id: str | None = typer.Argument(None, help="Optional proposal ID to filter by"),
    output_format: Literal["text", "json"] = typer.Option("text", "--format"),
) -> None:
    """Display the append-only SQLite governance audit trail."""
    settings = AppSettings()
    store, _ = _get_governance_stack(settings)
    events = store.list_audit_events(entity_id=proposal_id)

    if output_format == "json":
        typer.echo(json.dumps([e.model_dump(mode="json") for e in events], indent=2))
        return

    if not events:
        console.print("[dim]No audit events recorded.[/dim]")
        return

    table = Table(title=f"Audit Trail ({proposal_id or 'all events'})")
    table.add_column("Timestamp", style="dim")
    table.add_column("Event", style="cyan")
    table.add_column("Actor", style="green")
    table.add_column("Entity")
    table.add_column("Metadata")
    for ev in events:
        table.add_row(
            ev.timestamp.strftime("%Y-%m-%d %H:%M:%S UTC"),
            ev.event_type,
            ev.actor,
            ev.entity_id,
            json.dumps(ev.sanitized_metadata),
        )
    console.print(table)

@app.command("ask")
def ask(
    question: str = typer.Argument(..., help="Natural-language question for Jira Sherpa"),
    project: str | None = typer.Option(None, "--project"),
    config: Path | None = typer.Option(None, "--config"),
    output_format: Literal["text", "json"] = typer.Option("text", "--format"),
    mock: bool = typer.Option(False, "--mock"),
) -> None:
    """Route a natural-language question to a safe, read-only or gated workflow."""
    settings = AppSettings()
    resolved_project = _resolve_project(project, settings, mock)
    llm = _build_llm(settings, mock)
    decision = IntentRouter(llm).route(question)

    if decision.workflow == "unsupported":
        console.print(f"[red]BLOCKED BY ROUTER:[/red] {decision.reason}")
        raise typer.Exit(code=4)

    if decision.workflow == "suggest-owner" and not decision.issue_key:
        console.print("[yellow]CLARIFICATION NEEDED:[/yellow] Include a Jira issue key (e.g., SHERPA-8) for owner suggestions.")
        raise typer.Exit(code=2)

    if output_format == "text":
        console.print(f"[dim]Routed to:[/dim] [bold cyan]{decision.workflow}[/bold cyan] — {decision.reason}")

    req = WorkflowRequest(
        workflow=decision.workflow,
        project_key=resolved_project,
        issue_key=decision.issue_key,
        since=decision.since,
    )
    _run_workflow_cli(req, config, mock, output_format)


@app.command("serve")
def serve(
    host: str = typer.Option("127.0.0.1", "--host", help="Bind host"),
    port: int = typer.Option(8000, "--port", help="Bind port"),
    config: Path | None = typer.Option(None, "--config"),
    mock: bool = typer.Option(False, "--mock", help="Run web UI against mock Jira/LLM"),
) -> None:
    """Start the Jira Sherpa FastAPI web UI and control-plane API."""
    import uvicorn
    from jira_sherpa.web.api import create_app

    console.print(
        f"[green]Starting Jira Sherpa UI[/green] at http://{host}:{port} "
        f"(mode={'mock' if mock else 'live'})"
    )
    uvicorn.run(create_app(mock=mock, config_path=config), host=host, port=port)


@app.command("start")
def start(
    port: int = typer.Option(8765, "--port", help="Localhost port"),
    no_browser: bool = typer.Option(False, "--no-browser", help="Do not auto-open the browser"),
    ignore_env: bool = typer.Option(False, "--ignore-env", help="Ignore local .env file and use ~/.jira-sherpa only"),
    config: Path | None = typer.Option(None, "--config"),
    mock: bool = typer.Option(False, "--mock", help="Run in offline mock mode"),
) -> None:
    """Launch the secured local Jira Sherpa server and open the browser Setup/Workspace UI."""
    if ignore_env:
        os.environ["JSHERPA_IGNORE_DOTENV"] = "1"
    
    import threading
    import webbrowser
    import uvicorn
    from jira_sherpa.web.api import create_app

    host = "127.0.0.1"
    token = secrets.token_urlsafe(24)
    url = f"http://{host}:{port}/?token={token}"

    console.print("[bold green]Jira Sherpa local control plane ready[/bold green]")
    console.print(f"Open: [cyan]{url}[/cyan]")
    console.print("[dim]Bound strictly to 127.0.0.1 with per-launch HttpOnly session protection.[/dim]")

    if not no_browser:
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()

    uvicorn.run(
        create_app(mock=mock, config_path=config, auth_token=token),
        host=host,
        port=port,
        log_level="warning",
    )

@app.command("projects")
def list_projects_cmd(
    live: bool = typer.Option(False, "--live", help="Fetch all accessible projects from Jira"),
    mock: bool = typer.Option(False, "--mock"),
) -> None:
    """List saved (or live Jira) projects and highlight the active default."""
    settings = AppSettings()
    store = UserConfigStore()
    saved = set(store.list_saved_projects())
    if live or mock:
        gateway = _build_gateway(settings, mock)
        for p in gateway.list_projects():
            saved.add(p.key)
            console.print(f"  {'*' if p.key == settings.default_project else ' '} [bold]{p.key}[/bold] — {p.name}")
        return
    if not saved:
        console.print("[dim]No saved projects yet. Run `jsherpa start` or `jsherpa switch <KEY>`.[/dim]")
        return
    for key in sorted(saved):
        marker = "[green]*[/green]" if key == settings.default_project else " "
        console.print(f"  {marker} [bold]{key}[/bold]")


@app.command("switch")
def switch_project(
    project_key: str = typer.Argument(..., help="Jira project key to make active"),
    sync: bool = typer.Option(False, "--sync", help="Also sync team members from Jira for this project"),
    mock: bool = typer.Option(False, "--mock"),
) -> None:
    """Switch the active default Jira project shared by CLI and Web UI."""
    key = project_key.strip().upper()
    store = UserConfigStore()
    uc = store.load() if store.exists() else UserConfig()
    uc.default_project = key
    known = set(store.list_saved_projects())
    known.add(key)
    uc.known_projects = sorted(known)
    store.save(uc)
    console.print(f"[green]Active project switched to[/green] [bold]{key}[/bold]")

    if sync:
        settings = AppSettings()
        gateway = _build_gateway(settings, mock)
        team_path = settings.resolve_team_config(key)
        repo = TeamConfigRepository(team_path)
        policy = repo.build_or_sync_from_users(project_key=key, users=gateway.list_project_users(key), sync=True)
        repo.save_policy(policy)
        console.print(f"[green]Synced {len(policy.members)} team member(s) to {team_path}[/green]")


@app.command("reset")
def reset_env(
    include_db: bool = typer.Option(False, "--include-db", help="Also delete SQLite proposals and audit trail"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation prompt"),
) -> None:
    """Destroy saved ~/.jira-sherpa config, team policies, and OS keychain secrets."""
    store = UserConfigStore()
    if not yes:
        confirmed = typer.confirm(f"Wipe Jira Sherpa config and OS keychain secrets in {store.base_dir}?")
        if not confirmed:
            raise typer.Exit(code=0)
    result = store.reset(include_db=include_db)
    console.print(f"[yellow]Local Jira Sherpa environment reset[/yellow] ({len(result['removed'])} items cleared).")
    if Path(".env").exists():
        console.print("[dim]Note: A local .env file still exists in this folder; pass --ignore-env or delete it manually if desired.[/dim]")