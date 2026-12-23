from __future__ import annotations

import secrets
import uuid
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, RedirectResponse
from pydantic import BaseModel

from jira_sherpa.ai.factory import build_llm_adapter
from jira_sherpa.ai.providers.base import LLMAdapter
from jira_sherpa.ai.router import IntentRouter
from jira_sherpa.application.workflows.models import WorkflowRequest, WorkflowResult
from jira_sherpa.application.workflows.runner import WorkflowRunner
from jira_sherpa.config import AppSettings
from jira_sherpa.domain.models.team import TeamPolicy
from jira_sherpa.governance.executor import MutationExecutor, StaleStateError
from jira_sherpa.governance.service import GovernanceError, GovernanceService
from jira_sherpa.integrations.jira.base import JiraGateway
from jira_sherpa.integrations.jira.mcp_adapter import MCPJiraGateway
from jira_sherpa.integrations.jira.mock import MockJiraGateway
from jira_sherpa.integrations.mcp.client import MCPStdioClient
from jira_sherpa.persistence.repositories.team_config import TeamConfigRepository
from jira_sherpa.persistence.sqlite_store import GovernanceStore
from jira_sherpa.persistence.user_config import UserConfig, UserConfigStore, mask_secret

STATIC_DIR = Path(__file__).parent / "static"
SESSION_COOKIE = "jsherpa_session"
DEFAULT_MCP_CMD = "uvx mcp-atlassian"


class AskPayload(BaseModel):
    question: str
    project_key: str | None = None


class WorkflowPayload(BaseModel):
    project_key: str | None = None
    sprint_id: int | None = None
    issue_key: str | None = None
    since: str | None = None
    target_date: str | None = None


class ApprovePayload(BaseModel):
    approver_id: str


class ApplyPayload(BaseModel):
    project_key: str | None = None


class TestJiraPayload(BaseModel):
    jira_site_url: str
    jira_username: str
    jira_api_token: str | None = None
    mcp_server_command: str | None = None


class TestLLMPayload(BaseModel):
    llm_provider: str
    llm_api_key: str | None = None
    llm_model: str | None = None
    llm_base_url: str | None = None


class SaveSetupPayload(BaseModel):
    jira_site_url: str
    jira_username: str
    jira_api_token: str | None = None
    mcp_server_command: str | None = None
    default_project: str
    llm_provider: str = "deepseek"
    llm_api_key: str | None = None
    llm_model: str | None = None
    llm_base_url: str | None = None
    authorized_approvers: str | None = None
    write_mode_enabled: bool = False
    sync_team: bool = True


class SaveTeamPayload(BaseModel):
    project_key: str | None = None
    policy: dict[str, Any]

class SwitchProjectPayload(BaseModel):
    project_key: str
    sync_team: bool = False


class ResetEnvPayload(BaseModel):
    include_db: bool = False
    delete_local_dotenv: bool = False


def create_app(
    mock: bool = False,
    config_path: Path | None = None,
    auth_token: str | None = None,
) -> FastAPI:
    app = FastAPI(title="Jira Sherpa Control Plane", version="0.1.0")

    if auth_token:

        @app.middleware("http")
        async def local_session_guard(request: Request, call_next):
            # Exchange initial ?token=<secret> on "/" for an HttpOnly cookie
            if request.url.path == "/" and request.query_params.get("token"):
                provided = request.query_params.get("token", "")
                if secrets.compare_digest(provided, auth_token):
                    resp = RedirectResponse(url="/", status_code=302)
                    resp.set_cookie(
                        key=SESSION_COOKIE,
                        value=auth_token,
                        httponly=True,
                        samesite="strict",
                    )
                    return resp

            cookie_val = request.cookies.get(SESSION_COOKIE, "")
            header_val = request.headers.get("X-Sherpa-Token", "")
            authorized = secrets.compare_digest(cookie_val, auth_token) or secrets.compare_digest(
                header_val, auth_token
            )

            if not authorized:
                if request.url.path.startswith("/api/"):
                    return JSONResponse(
                        status_code=401,
                        content={"detail": "Unauthorized local session. Open the tokenized URL printed by `jsherpa start`."},
                    )
                return PlainTextResponse(
                    "Jira Sherpa local session required. Open the URL printed in your terminal.",
                    status_code=401,
                )
            return await call_next(request)

    def _resolve_project(requested: str | None, settings: AppSettings) -> str:
        if requested and requested.strip():
            return requested.strip().upper()
        if settings.default_project:
            return settings.default_project
        if mock:
            return "PROJ"
        raise HTTPException(
            status_code=400,
            detail="No project configured yet. Complete the Setup tab first.",
        )

    def _build_gateway(settings: AppSettings) -> JiraGateway:
        if mock:
            return MockJiraGateway()
        if not settings.mcp_server_command or not settings.jira_site_url:
            raise HTTPException(
                status_code=503,
                detail="Jira is not configured yet. Complete the Setup tab first.",
            )
        mcp_env = {
            "JIRA_URL": settings.jira_site_url,
            "JIRA_USERNAME": settings.jira_username or "",
            "JIRA_API_TOKEN": settings.jira_api_token.get_secret_value()
            if settings.jira_api_token
            else "",
        }
        return MCPJiraGateway(MCPStdioClient(settings.mcp_server_command, env_overrides=mcp_env))

    def _build_llm(settings: AppSettings) -> LLMAdapter:
        try:
            return build_llm_adapter(
                provider=settings.llm_provider,
                api_key=settings.llm_api_key.get_secret_value() if settings.llm_api_key else None,
                base_url=settings.llm_base_url,
                model=settings.llm_model,
                mock=mock,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    def _get_governance(settings: AppSettings) -> tuple[GovernanceStore, GovernanceService]:
        db_file = Path(settings.jsherpa_db_url.replace("sqlite:///", ""))
        store = GovernanceStore(db_file)
        secret = settings.approval_secret.get_secret_value() if settings.approval_secret else None
        gov = GovernanceService(
            store=store,
            approval_secret=secret,
            authorized_approvers=settings.approver_allowlist(),
        )
        return store, gov

    def _execute_workflow(req: WorkflowRequest) -> dict[str, Any]:
        settings = AppSettings()
        gateway = _build_gateway(settings)
        llm = _build_llm(settings)
        team_path = settings.resolve_team_config(req.project_key, config_path)
        runner = WorkflowRunner(
            gateway=gateway,
            team_repo=TeamConfigRepository(team_path),
            llm=llm,
        )
        result: WorkflowResult = runner.run(req)

        saved_ids: list[str] = []
        if result.proposals:
            _, gov = _get_governance(settings)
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

        payload = result.model_dump(mode="json")
        payload["saved_proposal_ids"] = saved_ids
        return payload

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        settings = AppSettings()
        store = UserConfigStore()
        configured = mock or bool(
            settings.jira_site_url
            and settings.mcp_server_command
            and settings.jira_api_token
            and (settings.default_project or store.is_configured())
        )
        return {
            "status": "ok",
            "mode": "mock" if mock else "live",
            "configured": configured,
            "default_project": settings.default_project or ("PROJ" if mock else ""),
            "llm_provider": "mock" if mock else settings.llm_provider,
            "jira_site_url": settings.jira_site_url,
            "write_mode_enabled": settings.write_mode_enabled,
            "authorized_approvers": sorted(settings.approver_allowlist()),
            "authorized_approvers_count": len(settings.approver_allowlist()),
        }

    # --- Setup Wizard Endpoints ---

    @app.get("/api/setup/status")
    def setup_status() -> dict[str, Any]:
        settings = AppSettings()
        store = UserConfigStore()
        uc = store.load() if store.exists() else UserConfig()
        jira_token = settings.jira_api_token.get_secret_value() if settings.jira_api_token else store.get_secret("jira_api_token")
        llm_key = settings.llm_api_key.get_secret_value() if settings.llm_api_key else store.get_secret("llm_api_key")

        return {
            "configured": mock or bool(settings.jira_site_url and jira_token and settings.default_project),
            "config_dir": str(store.base_dir),
            "env_file_detected": Path(".env").exists(),
            "jira_site_url": settings.jira_site_url or uc.jira_site_url or "",
            "jira_username": settings.jira_username or uc.jira_username or "",
            "mcp_server_command": settings.mcp_server_command or uc.mcp_server_command or DEFAULT_MCP_CMD,
            "default_project": settings.default_project or uc.default_project or ("PROJ" if mock else ""),
            "llm_provider": settings.llm_provider or uc.llm_provider or "deepseek",
            "llm_model": settings.llm_model or uc.llm_model or "",
            "llm_base_url": settings.llm_base_url or uc.llm_base_url or "",
            "authorized_approvers": settings.authorized_approvers or uc.authorized_approvers or "",
            "write_mode_enabled": settings.write_mode_enabled,
            "jira_token_set": bool(jira_token),
            "jira_token_masked": mask_secret(jira_token),
            "llm_key_set": bool(llm_key),
            "llm_key_masked": mask_secret(llm_key),
        }

    @app.post("/api/setup/test-jira")
    def test_jira(body: TestJiraPayload) -> dict[str, Any]:
        if mock:
            projects = MockJiraGateway().list_projects()
            return {"ok": True, "projects": [p.model_dump() for p in projects]}

        store = UserConfigStore()
        settings = AppSettings()
        token = (body.jira_api_token or "").strip() or (
            settings.jira_api_token.get_secret_value() if settings.jira_api_token else store.get_secret("jira_api_token")
        )
        if not token:
            raise HTTPException(status_code=400, detail="Jira API token is required.")

        mcp_cmd = (body.mcp_server_command or "").strip() or DEFAULT_MCP_CMD
        gateway = MCPJiraGateway(
            MCPStdioClient(
                mcp_cmd,
                env_overrides={
                    "JIRA_URL": body.jira_site_url.strip().rstrip("/"),
                    "JIRA_USERNAME": body.jira_username.strip(),
                    "JIRA_API_TOKEN": token,
                },
            )
        )
        try:
            projects = gateway.list_projects()
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Jira MCP connection failed: {exc}")

        if not projects:
            raise HTTPException(
                status_code=400,
                detail="Connected to Jira MCP, but no accessible projects were returned. Verify your site URL, email, and API token.",
            )
        return {"ok": True, "projects": [p.model_dump() for p in projects]}

    @app.post("/api/setup/test-llm")
    def test_llm(body: TestLLMPayload) -> dict[str, Any]:
        store = UserConfigStore()
        settings = AppSettings()
        requested_provider = (body.llm_provider or "mock").strip().lower()
        saved_provider = (settings.llm_provider or "mock").strip().lower()

        entered_key = (body.llm_api_key or "").strip()
        key_source = "entered"
        api_key: str | None = entered_key or None

        if not api_key and requested_provider != "mock":
            if requested_provider != saved_provider:
                raise HTTPException(
                    status_code=400,
                    detail=f"Enter an API key for '{requested_provider}' (saved key belongs to '{saved_provider}').",
                )
            if settings.llm_api_key:
                api_key = settings.llm_api_key.get_secret_value()
                key_source = ".env" if Path(".env").exists() and not store.get_secret("llm_api_key") else "saved keychain"
            elif store.get_secret("llm_api_key"):
                api_key = store.get_secret("llm_api_key")
                key_source = "saved keychain"

        if requested_provider != "mock" and not api_key:
            raise HTTPException(
                status_code=400,
                detail=f"No API key provided or saved for '{requested_provider}'. Paste a key to test.",
            )

        try:
            adapter = build_llm_adapter(
                provider=requested_provider,
                api_key=api_key,
                base_url=(body.llm_base_url or "").strip() or None,
                model=(body.llm_model or "").strip() or None,
                mock=mock or requested_provider == "mock",
            )
            reply = adapter.synthesize("Reply with OK only.", "Health check ping.")
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"LLM test failed: {exc}")

        return {
            "ok": True,
            "key_source": "mock" if (mock or requested_provider == "mock") else f"{key_source} ({mask_secret(api_key)})",
            "sample_reply": reply[:120],
        }

    @app.post("/api/setup/save")
    def save_setup(body: SaveSetupPayload) -> dict[str, Any]:
        store = UserConfigStore()
        project_key = body.default_project.strip().upper()
        if not project_key:
            raise HTTPException(status_code=400, detail="Default project key is required.")

        approvers = (body.authorized_approvers or "").strip() or body.jira_username.strip() or "local-lead"
        existing_projects = store.list_saved_projects()
        if project_key not in existing_projects:
            existing_projects.append(project_key)
        uc = UserConfig(
            jira_site_url=body.jira_site_url.strip().rstrip("/"),
            jira_username=body.jira_username.strip(),
            mcp_server_command=(body.mcp_server_command or "").strip() or DEFAULT_MCP_CMD,
            default_project=project_key,
            llm_provider=body.llm_provider.strip().lower() or "deepseek",
            llm_model=(body.llm_model or "").strip() or None,
            llm_base_url=(body.llm_base_url or "").strip() or None,
            authorized_approvers=approvers,
            write_mode_enabled=body.write_mode_enabled,
            known_projects=sorted(existing_projects)
        )
        saved_path = store.save(uc)

        secret_backends: dict[str, str] = {}
        if body.jira_api_token and body.jira_api_token.strip():
            secret_backends["jira_api_token"] = store.set_secret("jira_api_token", body.jira_api_token)
        if body.llm_api_key and body.llm_api_key.strip():
            secret_backends["llm_api_key"] = store.set_secret("llm_api_key", body.llm_api_key)
        store.ensure_approval_secret()

        synced_members = 0
        sync_warning: str | None = None
        if body.sync_team:
            try:
                settings = AppSettings()
                gateway = _build_gateway(settings)
                users = gateway.list_project_users(project_key)
                team_path = settings.resolve_team_config(project_key, config_path)
                repo = TeamConfigRepository(team_path)
                policy = repo.build_or_sync_from_users(project_key=project_key, users=users, sync=True)
                repo.save_policy(policy)
                synced_members = len(policy.members)
            except Exception as exc:
                sync_warning = f"Saved settings, but team sync skipped: {exc}"

        return {
            "ok": True,
            "config_path": str(saved_path),
            "default_project": project_key,
            "secret_backends": secret_backends,
            "synced_members": synced_members,
            "warning": sync_warning,
        }

    @app.get("/api/projects")
    def list_projects_api(refresh: bool = False) -> dict[str, Any]:
        settings = AppSettings()
        store = UserConfigStore()
        saved = store.list_saved_projects()
        live: list[dict[str, Any]] = []
        warning: str | None = None

        if refresh:
            try:
                gateway = _build_gateway(settings)
                live = [p.model_dump() for p in gateway.list_projects()]
                for p in live:
                    if p["key"] not in saved:
                        saved.append(p["key"])
            except Exception as exc:
                warning = str(exc)

        current = settings.default_project or ("PROJ" if mock else "")
        if current and current not in saved:
            saved.append(current)

        return {
            "current": current,
            "projects": sorted(set(saved)),
            "live_projects": live,
            "warning": warning,
        }

    @app.post("/api/projects/switch")
    def switch_project_api(body: SwitchProjectPayload) -> dict[str, Any]:
        project_key = body.project_key.strip().upper()
        if not project_key:
            raise HTTPException(status_code=400, detail="Project key cannot be empty.")

        store = UserConfigStore()
        uc = store.load() if store.exists() else UserConfig()
        uc.default_project = project_key
        known = set(store.list_saved_projects())
        known.add(project_key)
        uc.known_projects = sorted(known)
        store.save(uc)

        synced_members = 0
        if body.sync_team:
            settings = AppSettings()
            gateway = _build_gateway(settings)
            users = gateway.list_project_users(project_key)
            team_path = settings.resolve_team_config(project_key, config_path)
            repo = TeamConfigRepository(team_path)
            policy = repo.build_or_sync_from_users(project_key=project_key, users=users, sync=True)
            repo.save_policy(policy)
            synced_members = len(policy.members)

        return {
            "ok": True,
            "current": project_key,
            "projects": uc.known_projects,
            "synced_members": synced_members,
        }

    @app.post("/api/setup/reset")
    def reset_setup(body: ResetEnvPayload) -> dict[str, Any]:
        store = UserConfigStore()
        result = store.reset(include_db=body.include_db)
        dotenv_deleted = False
        if body.delete_local_dotenv and Path(".env").exists():
            Path(".env").unlink()
            dotenv_deleted = True
        return {"ok": True, **result, "dotenv_deleted": dotenv_deleted}

    # --- Team & WIP Editor Endpoints ---

    @app.get("/api/team")
    def get_team(project_key: str | None = None) -> dict[str, Any]:
        settings = AppSettings()
        resolved = _resolve_project(project_key, settings)
        team_path = settings.resolve_team_config(resolved, config_path)
        policy, loaded = TeamConfigRepository(team_path).get_policy(resolved)
        return {
            "project_key": resolved,
            "loaded_from_file": loaded,
            "path": str(team_path),
            "policy": policy.model_dump(mode="json"),
        }

    @app.post("/api/team")
    def save_team(body: SaveTeamPayload) -> dict[str, Any]:
        settings = AppSettings()
        resolved = _resolve_project(body.project_key or body.policy.get("project_key"), settings)
        try:
            policy = TeamPolicy.model_validate(body.policy)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Invalid team policy: {exc}")
        team_path = settings.resolve_team_config(resolved, config_path)
        saved_path = TeamConfigRepository(team_path).save_policy(policy)
        return {"ok": True, "path": str(saved_path), "member_count": len(policy.members)}

    @app.post("/api/team/sync")
    def sync_team(project_key: str | None = None) -> dict[str, Any]:
        settings = AppSettings()
        resolved = _resolve_project(project_key, settings)
        gateway = _build_gateway(settings)
        users = gateway.list_project_users(resolved)
        team_path = settings.resolve_team_config(resolved, config_path)
        repo = TeamConfigRepository(team_path)
        policy = repo.build_or_sync_from_users(project_key=resolved, users=users, sync=True)
        saved_path = repo.save_policy(policy)
        return {
            "ok": True,
            "path": str(saved_path),
            "policy": policy.model_dump(mode="json"),
        }

    # --- Workflows & Governance Endpoints ---

    @app.post("/api/ask")
    def ask(body: AskPayload) -> dict[str, Any]:
        settings = AppSettings()
        resolved = _resolve_project(body.project_key, settings)
        llm = _build_llm(settings)
        decision = IntentRouter(llm).route(body.question)

        if decision.workflow == "unsupported":
            raise HTTPException(status_code=403, detail=f"BLOCKED BY ROUTER: {decision.reason}")
        if decision.workflow == "suggest-owner" and not decision.issue_key:
            raise HTTPException(
                status_code=400,
                detail="Include a Jira issue key (e.g., SHERPA-8) for owner suggestions.",
            )

        req = WorkflowRequest(
            workflow=decision.workflow,
            project_key=resolved,
            issue_key=decision.issue_key,
            since=decision.since,
        )
        result = _execute_workflow(req)
        return {"route": decision.model_dump(mode="json"), "result": result}

    @app.post("/api/workflows/{workflow}")
    def run_workflow(workflow: str, body: WorkflowPayload) -> dict[str, Any]:
        settings = AppSettings()
        resolved = _resolve_project(body.project_key, settings)
        req = WorkflowRequest(
            workflow=workflow,
            project_key=resolved,
            sprint_id=body.sprint_id,
            issue_key=body.issue_key,
            since=body.since,
            target_date=body.target_date,
        )
        try:
            return _execute_workflow(req)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.get("/api/proposals")
    def list_proposals(limit: int = 25) -> list[dict[str, Any]]:
        settings = AppSettings()
        store, _ = _get_governance(settings)
        return [p.model_dump(mode="json") for p in store.list_proposals(limit=limit)]

    @app.post("/api/proposals/{proposal_id}/approve")
    def approve_proposal(proposal_id: str, body: ApprovePayload) -> dict[str, Any]:
        settings = AppSettings()
        _, gov = _get_governance(settings)
        try:
            record = gov.approve_proposal(
                proposal_id,
                approver_id=body.approver_id,
                correlation_id=f"corr_{uuid.uuid4().hex[:8]}",
            )
        except GovernanceError as exc:
            raise HTTPException(status_code=403, detail=str(exc))
        return record.model_dump(mode="json")

    @app.post("/api/proposals/{proposal_id}/apply")
    def apply_proposal(proposal_id: str, body: ApplyPayload) -> dict[str, Any]:
        settings = AppSettings()
        resolved = _resolve_project(body.project_key, settings)
        gateway = _build_gateway(settings)
        store, gov = _get_governance(settings)
        team_path = settings.resolve_team_config(resolved, config_path)
        policy, _ = TeamConfigRepository(team_path).get_policy(resolved)
        executor = MutationExecutor(
            gateway=gateway,
            store=store,
            governance=gov,
            write_mode_enabled=settings.write_mode_enabled,
        )
        try:
            outcome = executor.apply(
                proposal_id,
                policy=policy,
                correlation_id=f"corr_{uuid.uuid4().hex[:8]}",
            )
        except GovernanceError as exc:
            raise HTTPException(status_code=403, detail=str(exc))
        except StaleStateError as exc:
            raise HTTPException(status_code=409, detail=str(exc))
        return outcome.proposal.model_dump(mode="json")

    @app.get("/api/audit")
    def audit(proposal_id: str | None = None) -> list[dict[str, Any]]:
        settings = AppSettings()
        store, _ = _get_governance(settings)
        events = store.list_audit_events(entity_id=proposal_id)
        return [e.model_dump(mode="json") for e in events]

    return app