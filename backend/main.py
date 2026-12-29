import asyncio
from contextlib import asynccontextmanager
import json
import aiohttp
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from starlette.requests import ClientDisconnect
from shared.errors import ApplicationError

from database import FIREBASE_AUTH_MODE, check_database, init_db, workspace_id
from features.assistant import api as assistant, knowledge_api as assistant_knowledge, mcp_api as mcp_access, rag_api as assistant_rag
from features.automation import api as automation
from features.market import api as market
from features.portfolio import api as portfolio
from features.strategy import api as strategy
from features.telemetry import api as internal_telemetry
from features.transactions import api as transactions
from features.watchlist import api as watchlist
from features.workspace import api as workspace_access
from features.workspace.session import session_key, sign
from integrations.model.embeddings import validate_configuration as validate_embedding_configuration
from integrations.model.providers import configured_generator
from features.assistant.portfolio import load_industries
from integrations.http_client import close_http_client, init_http_client
from features.telemetry.repository import UsageStore
from features.telemetry.metrics import RequestTelemetry


@asynccontextmanager
async def lifespan(app: FastAPI):
    validate_embedding_configuration()
    init_db()
    await init_http_client()
    try:
        app.state.assistant_industries = load_industries()
        app.state.mcp_slots = asyncio.Semaphore(4)
        async with aiohttp.ClientSession() as model_http:
            app.state.assistant_model, app.state.assistant_config_error = configured_generator(model_http)
            telemetry = UsageStore.load()
            app.state.model_usage = telemetry
            try:
                yield
            finally:
                if telemetry:
                    await telemetry.db.dispose()
    finally:
        await close_http_client()


app = FastAPI(title="QuantFolio API", version="2.0.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.exception_handler(ApplicationError)
async def use_case_error(_request: Request, error: ApplicationError):
    body = {"detail": error.detail}
    if error.code:
        body["code"] = error.code
    return JSONResponse(body, status_code=error.status_code)


app.add_middleware(workspace_access.WorkspaceScope)
app.add_middleware(RequestTelemetry)

app.include_router(internal_telemetry.router)
app.include_router(workspace_access.router)
app.add_api_route("/api/logout", workspace_access.logout, methods=["POST"], status_code=204)
app.include_router(market.router)
app.include_router(portfolio.router)
app.include_router(automation.router)
app.include_router(assistant.router)
app.include_router(assistant_knowledge.router)
app.include_router(assistant_rag.router)
app.include_router(mcp_access.router)
app.include_router(transactions.router)
app.include_router(strategy.router)
app.include_router(watchlist.router)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/ready")
async def ready(request: Request):
    # Reuse an outstanding probe if callers time out while a connection is opening.
    state = request.app.state
    probe = getattr(state, "database_probe", None)
    if probe is None or probe.done():
        probe = state.database_probe = asyncio.create_task(asyncio.to_thread(check_database))
    try:
        async with asyncio.timeout(2):
            available = await asyncio.shield(probe)
    except TimeoutError:
        available = False
    return JSONResponse(
        {"status": "ready" if available else "not_ready", "database": "ok" if available else "unavailable"},
        status_code=200 if available else 503, headers={"Cache-Control": "no-store"},
    )


@app.get("/api/access")
def access(request: Request):
    result = {"authenticated": True}
    if fb_user := request.scope.get("firebase_user"):
        resolved_ws = request.scope.get("workspace_resolved_id") or fb_user.get("uid")
        result["user"] = {
            "uid": fb_user.get("uid"),
            "email": fb_user.get("email"),
            "email_verified": bool(fb_user.get("email_verified", False)),
            "name": fb_user.get("name"),
            "picture": fb_user.get("picture"),
        }
        result["workspace_shared"] = bool(request.scope.get("workspace_shared", False))
        result["trade_retry_scope"] = resolved_ws
        return result
    if nonce := request.scope.get("workspace_nonce"):
        result["workspace_session"] = nonce
        if key := session_key():
            result["trade_retry_scope"] = sign(key, f"trade-retry:{workspace_id.get()}")
    return result


_SYNC_MAX_BODY_BYTES = 5 * 1024 * 1024


@app.get("/api/workspace/sync/export")
async def workspace_sync_export(request: Request):
    if not FIREBASE_AUTH_MODE:
        return JSONResponse({"detail": "Not Found"}, status_code=404)
    fb_user = request.scope.get("firebase_user") or {}
    if not fb_user.get("email_verified"):
        return JSONResponse(
            {"detail": "请先完成邮箱验证后再执行云端数据同步。"},
            status_code=403,
            headers={"Cache-Control": "no-store"},
        )
    from integrations.firebase_store import export_workspace_snapshot

    ws_id = request.scope.get("workspace_resolved_id") or fb_user.get("uid")
    is_shared = bool(request.scope.get("workspace_shared", False))
    snapshot = await asyncio.to_thread(export_workspace_snapshot, ws_id, is_shared=is_shared)
    return JSONResponse(snapshot, headers={"Cache-Control": "no-store"})


@app.post("/api/workspace/sync/import")
async def workspace_sync_import(request: Request):
    if not FIREBASE_AUTH_MODE:
        return JSONResponse({"detail": "Not Found"}, status_code=404)
    fb_user = request.scope.get("firebase_user") or {}
    if not fb_user.get("email_verified"):
        return JSONResponse(
            {"detail": "请先完成邮箱验证后再执行云端数据同步。"},
            status_code=403,
            headers={"Cache-Control": "no-store"},
        )
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type != "application/json":
        return JSONResponse({"detail": "请使用 application/json 格式提交同步快照。"}, status_code=415)

    body = bytearray()
    try:
        async with asyncio.timeout(15):
            async for chunk in request.stream():
                if len(body) + len(chunk) > _SYNC_MAX_BODY_BYTES:
                    return JSONResponse({"detail": "同步数据体积超过 5 MiB 上限。"}, status_code=413)
                body.extend(chunk)
    except (TimeoutError, ClientDisconnect):
        return JSONResponse({"detail": "请求超时或连接中断。"}, status_code=408)

    try:
        payload = json.loads(body)
        if not isinstance(payload, dict):
            raise ValueError("同步请求体必须是 JSON 对象")
        tables = payload.get("tables")
        if not isinstance(tables, dict):
            raise ValueError("同步请求体缺少 tables 对象")
        expected_hash = payload.get("expected_revision_hash")
        if expected_hash == "":
            expected_hash = None
        if expected_hash is not None and not isinstance(expected_hash, str):
            raise ValueError("expected_revision_hash 必须是字符串或 null")
    except (ValueError, TypeError) as exc:
        return JSONResponse({"detail": str(exc)}, status_code=422)

    from integrations.firebase_store import ConflictError, import_workspace_snapshot

    ws_id = request.scope.get("workspace_resolved_id") or fb_user.get("uid")
    is_shared = bool(request.scope.get("workspace_shared", False))
    try:
        result = await asyncio.to_thread(
            import_workspace_snapshot,
            ws_id,
            tables,
            fb_user,
            is_shared=is_shared,
            expected_revision_hash=expected_hash,
        )
    except ConflictError as exc:
        return JSONResponse({"detail": str(exc), "code": "sync_conflict"}, status_code=409)
    except (ValueError, TypeError, SQLAlchemyError) as exc:
        return JSONResponse({"detail": f"同步快照校验失败: {exc}"}, status_code=422)

    return JSONResponse(result, headers={"Cache-Control": "no-store"})


def _mount_frontend_if_available():
    import os
    from pathlib import Path
    from fastapi.responses import FileResponse
    from fastapi.staticfiles import StaticFiles

    if os.getenv("SERVE_FRONTEND", "").lower() != "true" and os.getenv("FIREBASE_AUTH_MODE", "").lower() != "true":
        return
    dist_dir = Path(__file__).resolve().parents[1] / "frontend" / "dist"
    index_html = dist_dir / "index.html"
    workspace_html = dist_dir / "workspace.html"
    assets_dir = dist_dir / "assets"
    if not (index_html.is_file() and workspace_html.is_file()):
        return
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="frontend-assets")

    @app.get("/", include_in_schema=False)
    def serve_cover():
        return FileResponse(str(index_html), headers={"Cache-Control": "no-store"})

    @app.get("/{full_path:path}", include_in_schema=False)
    def serve_spa(full_path: str):
        candidate = (dist_dir / full_path).resolve()
        try:
            candidate.relative_to(dist_dir.resolve())
        except ValueError:
            return JSONResponse({"detail": "Not Found"}, status_code=404)
        if full_path and candidate.is_file():
            return FileResponse(str(candidate))
        return FileResponse(str(workspace_html), headers={"Cache-Control": "no-store"})


_mount_frontend_if_available()
