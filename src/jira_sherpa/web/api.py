from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from jira_sherpa.ai.factory import build_llm_adapter
from jira_sherpa.ai.providers.base import LLMAdapter
from jira_sherpa.ai.router import IntentRouter
from jira_sherpa.application.workflows.models import WorkflowRequest, WorkflowResult
from jira_sherpa.application.workflows.runner import WorkflowRunner
from jira_sherpa.config import AppSettings
from jira_sherpa.governance.executor import MutationExecutor, StaleStateError
from jira_sherpa.governance.service import GovernanceError, GovernanceService
from jira_sherpa.integrations.jira.base import JiraGateway
from jira_sherpa.integrations.jira.mcp_adapter import MCPJiraGateway
from jira_sherpa.integrations.jira.mock import MockJiraGateway
from jira_sherpa.integrations.mcp.client import MCPStdioClient
from jira_sherpa.persistence.repositories.team_config import TeamConfigRepository
from jira_sherpa.persistence.sqlite_store import GovernanceStore

STATIC_DIR = Path(__file__).parent / "static"


class AskPayload(BaseModel):
    question: str
    project_key: str = "SHERPA"


class WorkflowPayload(BaseModel):
    project_key: str = "SHERPA"
    sprint_id: int | None = None
    issue_key: str | None = None
    since: str | None = None
    target_date: str | None = None


class ApprovePayload(BaseModel):
    approver_id: str


class ApplyPayload(BaseModel):
    project_key: str = "SHERPA"


def create_app(mock: bool = False, config_path: Path = Path("./config/team.yaml")) -> FastAPI:
    app = FastAPI(title="Jira Sherpa Control Plane", version="0.1.0")

    def _build_gateway(settings: AppSettings) -> JiraGateway:
        if mock:
            return MockJiraGateway()
        if not settings.mcp_server_command or not settings.jira_site_url:
            raise HTTPException(
                status_code=503,
                detail="Live mode requires JIRA_SITE_URL and MCP_SERVER_COMMAND in .env.",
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
            raise HTTPException(status_code=500, detail=str(exc))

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
        runner = WorkflowRunner(
            gateway=gateway,
            team_repo=TeamConfigRepository(config_path),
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
        return {
            "status": "ok",
            "mode": "mock" if mock else "live",
            "llm_provider": "mock" if mock else settings.llm_provider,
            "jira_site_url": settings.jira_site_url,
            "write_mode_enabled": settings.write_mode_enabled,
            "authorized_approvers_count": len(settings.approver_allowlist()),
        }

    @app.post("/api/ask")
    def ask(body: AskPayload) -> dict[str, Any]:
        settings = AppSettings()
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
            project_key=body.project_key,
            issue_key=decision.issue_key,
            since=decision.since,
        )
        result = _execute_workflow(req)
        return {"route": decision.model_dump(mode="json"), "result": result}

    @app.post("/api/workflows/{workflow}")
    def run_workflow(workflow: str, body: WorkflowPayload) -> dict[str, Any]:
        req = WorkflowRequest(
            workflow=workflow,
            project_key=body.project_key,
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
        gateway = _build_gateway(settings)
        store, gov = _get_governance(settings)
        policy, _ = TeamConfigRepository(config_path).get_policy(body.project_key)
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