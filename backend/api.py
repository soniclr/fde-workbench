"""Loopback FastAPI transport; domain and storage are owned by WorkbenchService."""

from __future__ import annotations

from contextlib import asynccontextmanager
import hmac
import os
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field, StrictInt

from backend.config import APP_ID, SOURCE_ROOT, app_version
from backend.domain import MAX_BODY, WorkbenchError
from backend.service import WorkbenchService


class RequestFields(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PathRequest(RequestFields):
    path: str = Field(min_length=1, max_length=4096)


class ConnectRequest(RequestFields):
    preview_token: str = Field(min_length=1, max_length=200)
    name: str | None = Field(default=None, max_length=100)


class SelectRequest(RequestFields):
    project_id: str = Field(min_length=1, max_length=200)


class RebindRequest(SelectRequest):
    preview_token: str = Field(min_length=1, max_length=200)


class ProjectCreatePreviewRequest(RequestFields):
    parent_path: str = Field(min_length=1, max_length=4096)
    name: str = Field(min_length=1, max_length=100)


class PreviewTokenRequest(RequestFields):
    preview_token: str = Field(min_length=1, max_length=200)


class ProjectRevisionRequest(SelectRequest):
    revision: StrictInt = Field(ge=0)


class ActionRequest(SelectRequest):
    revision: StrictInt = Field(ge=0)
    type: str = Field(min_length=1, max_length=100)
    payload: dict[str, Any]


def create_app(
    data_dir: Path,
    mode: Literal["personal", "demo"] = "personal",
    port: int = 8776,
    run_id: str | None = None,
) -> FastAPI:
    store = WorkbenchService(data_dir, mode=mode)

    @asynccontextmanager
    async def lifespan(application):
        try:
            yield
        finally:
            store.close()
            callback = getattr(application.state, "shutdown_callback", None)
            if callback:
                callback()

    app = FastAPI(
        title="FDE 个人工作台",
        version=app_version(),
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url="/api/openapi.json",
    )
    app.state.store = store
    app.state.run_id = run_id
    headers = {
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
        "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; connect-src 'self'; base-uri 'none'; "
        "frame-ancestors 'none'; form-action 'self'",
    }

    @app.middleware("http")
    async def local_boundary(request: Request, call_next):
        allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        if port == 80:
            allowed_hosts |= {"127.0.0.1", "localhost"}
        try:
            if request.headers.get("host") not in allowed_hosts:
                raise WorkbenchError("请求地址不正确", 403)
            origin = request.headers.get("origin")
            if origin and origin not in {"http://" + host for host in allowed_hosts}:
                raise WorkbenchError("只接受工作台本页发出的请求", 403)
            if request.url.path.startswith("/api/"):
                token = request.headers.get("x-workbench-token", "")
                if not token.isascii() or not hmac.compare_digest(token, store.token):
                    raise WorkbenchError("工作台会话已失效，请刷新页面", 403)
            if request.method == "POST":
                if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
                    raise WorkbenchError("请求需要使用 JSON 格式", 415)
                length = request.headers.get("content-length", "")
                if not length.isdigit():
                    raise WorkbenchError("缺少请求长度", 411)
                if not 0 < int(length) <= MAX_BODY:
                    raise WorkbenchError("本次提交内容过大", 413)
                content = bytearray()
                async for chunk in request.stream():
                    content.extend(chunk)
                    if len(content) > MAX_BODY:
                        raise WorkbenchError("本次提交内容过大", 413)
                if len(content) != int(length):
                    raise WorkbenchError("请求长度不正确", 400)
                request._body = bytes(content)
            response = await call_next(request)
        except WorkbenchError as exc:
            response = JSONResponse({"error": str(exc)}, status_code=exc.status)
        response.headers.update(headers)
        return response

    @app.exception_handler(WorkbenchError)
    async def workbench_error(request, exc):
        return JSONResponse({"error": str(exc)}, status_code=exc.status)

    @app.exception_handler(RequestValidationError)
    async def invalid_fields(request, exc):
        # Field paths are useful; request bodies and model inputs remain out of errors/logs.
        fields = [".".join(map(str, item["loc"])) for item in exc.errors()]
        return JSONResponse({"error": "请求字段格式不正确：" + "、".join(fields)}, status_code=422)

    @app.exception_handler(Exception)
    async def local_failure(request, exc):
        return JSONResponse({"error": "操作未完成，请重新读取并核对本地记录与备份。"}, status_code=500)

    @app.get("/health")
    def health():
        from backend.database import schema_status

        status = schema_status(store.data_dir / "workbench.sqlite3")
        return {
            "ok": True,
            "app": APP_ID,
            "app_version": app_version(),
            "schema_version": status.get("revision"),
            "schema": status,
            "instance_root": str(SOURCE_ROOT),
            "data_root": str(store.data_dir),
            "pid": os.getpid(),
            "mode": mode,
            "run_id": run_id,
        }

    @app.get("/api/state")
    def state(project_id: str | None = None):
        return store.state(project_id)

    @app.get("/api/portfolio")
    def portfolio():
        return store.portfolio()

    @app.get("/api/file")
    def source_file(project_id: str, path: str):
        return store.file(project_id, path)

    @app.post("/api/preview")
    def preview(body: PathRequest):
        return store.preview(body.path)

    @app.post("/api/connect")
    def connect(body: ConnectRequest):
        return store.connect(body.preview_token, body.name)

    @app.post("/api/rebind")
    def rebind(body: RebindRequest):
        return store.rebind(body.project_id, body.preview_token)

    @app.post("/api/projects/create-preview")
    def preview_create_project(body: ProjectCreatePreviewRequest):
        return store.preview_create_project(body.parent_path, body.name)

    @app.post("/api/projects/create")
    def create_project(body: PreviewTokenRequest):
        return store.create_project(body.preview_token)

    @app.post("/api/projects/initialize-preview")
    def preview_initialize_project(body: PathRequest):
        return store.preview_initialize_project(body.path)

    @app.post("/api/projects/initialize")
    def initialize_project(body: PreviewTokenRequest):
        return store.initialize_project(body.preview_token)

    @app.post("/api/projects/remove")
    def remove_project(body: ProjectRevisionRequest):
        return store.remove_project(body.project_id, body.revision)

    @app.post("/api/projects/restore")
    def restore_project(body: ProjectRevisionRequest):
        return store.restore_project(body.project_id, body.revision)

    @app.post("/api/select")
    def select(body: SelectRequest):
        return store.select(body.project_id)

    @app.post("/api/action")
    def action(body: ActionRequest):
        return store.action(body.project_id, body.revision, body.type, body.payload)

    @app.post("/api/demo")
    def demo():
        if mode != "demo":
            raise WorkbenchError("个人模式不会载入演示数据；请使用 --mode demo 和独立数据目录", 403)
        return store.demo()

    @app.post("/api/retry-exports")
    def retry_exports(body: SelectRequest):
        return store.retry_exports(body.project_id)

    @app.post("/api/backup")
    def backup():
        from backend.backup import create_backup

        with store.lock:
            return create_backup(store.data_dir)

    @app.get("/")
    @app.get("/index.html")
    def index():
        path = SOURCE_ROOT / "frontend" / "index.html"
        content = path.read_text(encoding="utf-8").replace("__WORKBENCH_TOKEN__", store.token)
        return Response(content, media_type="text/html")

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon():
        return Response(status_code=204)

    @app.get("/{name}")
    def asset(name: str):
        if name not in {"app.js", "style.css"}:
            raise WorkbenchError("入口不存在", 404)
        media_type = "text/javascript" if name.endswith(".js") else "text/css"
        return Response((SOURCE_ROOT / "frontend" / name).read_bytes(), media_type=media_type)

    return app
