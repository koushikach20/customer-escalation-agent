"""FastAPI entry point for the persistent refund workflow."""

import re
from asyncio import to_thread
from collections.abc import AsyncIterator
from contextlib import ExitStack, asynccontextmanager
from dataclasses import replace
from functools import partial
from importlib import import_module
from typing import Annotated

import httpx
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from agent.approval import DecisionError
from agent.graph import build_graph
from agent.nodes import GraphDeps
from core.audit import AuditStore, AuditUnavailable
from core.config import Settings
from core.contracts import ApprovalDecision, ApprovalRequest, ApprovalStatus, AuditEvent
from core.llm.router import FallbackLLM
from domain.refunds.contracts import ResolveRequest, ResolveResponse
from domain.refunds.risk_policy import ApproverRole, hard_escalation_reasons
from domain.refunds.tools.registry import build_toolbox
from evaluation.policy_worker import PolicyWorker, build_policy_search
from service.storage import RequestStore, WorkflowBusy
from service.workflow import Workflow, response

_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}")


def _request_id(value: str) -> str:
    if not _ID.fullmatch(value):
        raise HTTPException(422, "Invalid request ID")
    return value


def _default_deps(settings: Settings, resources: ExitStack) -> GraphDeps:
    from core.llm.gemini import GeminiLLM
    from core.llm.groq_client import GroqLLM

    clients = [resources.enter_context(httpx.Client()) for _ in range(2)]
    llm = FallbackLLM(
        GeminiLLM(settings, http_client=clients[0]), GroqLLM(settings, http_client=clients[1]),
        stop_on_rate_limit=True,
    )
    # Load embedding dependencies before starting the shared worker's warm-up deadline.
    import_module("sentence_transformers")
    worker = PolicyWorker(partial(build_policy_search, settings), settings.eval_retrieval_warmup_timeout_seconds)
    resources.callback(worker.close)
    if worker.initialization_error:
        raise RuntimeError(f"Policy retrieval startup failed ({worker.initialization_error.value})")
    return GraphDeps(
        llm, build_toolbox(settings), worker.query, hard_escalation_reasons,
        scoped_retriever=worker.query_scoped,
        focused_retriever=worker.query_plan,
    )


def create_app(settings: Settings | None = None, *, deps: GraphDeps | None = None) -> FastAPI:
    """Create the service with shared production or injected offline dependencies."""
    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        settings.checkpoint_db.parent.mkdir(parents=True, exist_ok=True)
        with ExitStack() as resources:
            dependencies = deps or await to_thread(_default_deps, settings, resources)
            async with AsyncSqliteSaver.from_conn_string(str(settings.checkpoint_db)) as saver:
                await saver.setup()
                store = RequestStore(settings.checkpoint_db)
                audit = AuditStore(settings.audit_db)
                dependencies = replace(dependencies, audit=audit, approval_record=store.decision)
                app.state.workflow = Workflow(build_graph(dependencies, saver), store, audit, dependencies)
                yield

    app = FastAPI(title="Customer Escalation and Refund Resolver", lifespan=lifespan)
    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware, allow_origins=[origin.strip() for origin in settings.cors_origins.split(",")
                                           if origin.strip()],
            allow_methods=["GET", "POST"], allow_headers=["Content-Type", "X-Role"],
        )

    @app.exception_handler(WorkflowBusy)
    @app.exception_handler(AuditUnavailable)
    async def retryable_error(_request: Request, exc: WorkflowBusy | AuditUnavailable) -> JSONResponse:
        return JSONResponse(
            status_code=503, headers={"Retry-After": "1"},
            content={"detail": str(exc)},
        )

    def workflow() -> Workflow:
        return app.state.workflow

    def existing(request_id: str) -> ResolveRequest:
        request = workflow().store.read(_request_id(request_id))
        if request is None:
            raise HTTPException(404, "Unknown request")
        return request

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/resolve")
    async def resolve(request: ResolveRequest) -> ResolveResponse:
        _request_id(request.request_id)
        service = workflow()
        async with service.store.serialized():
            previous = service.store.read(request.request_id)
            if previous is None:
                service.store.submit(request)
            elif previous != request:
                raise HTTPException(409, "Request ID already in use")
            return response(await service.current(request))

    @app.get("/requests/{request_id}")
    async def request_status(request_id: str) -> ResolveResponse:
        service = workflow()
        async with service.store.serialized():
            return response(await service.current(existing(request_id)))

    @app.get("/requests/{request_id}/trace")
    async def trace(request_id: str) -> list[AuditEvent]:
        service = workflow()
        async with service.store.serialized():
            await service.current(existing(request_id))
            return service.audit.read(request_id)

    @app.get("/approvals")
    async def approvals(status: ApprovalStatus = ApprovalStatus.PENDING) -> list[ApprovalRequest]:
        service = workflow()
        queue = []
        async with service.store.serialized():
            for request_id in service.store.ids():
                state = await service.current(existing(request_id))
                approval = state.get("approval")
                if approval and approval.status == status:
                    queue.append(approval)
        return queue

    @app.post("/approvals/{approval_id}/decision")
    async def decide(
        approval_id: str, decision: ApprovalDecision, x_role: Annotated[str | None, Header()] = None,
    ) -> ResolveResponse:
        if not approval_id.startswith("appr_"):
            raise HTTPException(422, "Invalid approval ID")
        request_id = _request_id(approval_id.removeprefix("appr_"))
        if decision.approval_id != approval_id or not _ID.fullmatch(decision.approver):
            raise HTTPException(422, "Invalid decision identity")
        if decision.comment is not None and len(decision.comment) > 1000:
            raise HTTPException(422, "Decision comment is too long")
        service = workflow()
        async with service.store.serialized():
            request = existing(request_id)
            try:
                try:
                    role = ApproverRole(x_role)
                except ValueError as exc:
                    raise DecisionError(403, "A valid X-Role is required") from exc
                return response(await service.decide(request, decision, role))
            except DecisionError as exc:
                if exc.status in {403, 422, 503}:
                    service.denied(request_id, exc.status)
                raise HTTPException(exc.status, str(exc)) from exc

    return app
