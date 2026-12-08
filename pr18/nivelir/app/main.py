"""Контролер: HTTP-маршрути, власник, доступ, єдиний формат помилки, health.

Контракти — `docs/api.md` (і породжений `docs/openapi.json`). Помилка будь-
якого маршруту: `{"error": {"kind", "message", "retryable", "request_id"}}`
+ заголовок `X-Request-ID`; для 429/503 — `Retry-After`.

Власник ходу — анонімний ідентифікатор у cookie `nv_owner` (видається на
першому запиті). Доступ — `APP_ACCESS_TOKEN`: якщо задано, маршрути, що
викликають модель або показують дані, вимагають `Authorization: Bearer …`
або cookie `nv_token`, яку ставить `POST /api/login`.
"""

from __future__ import annotations

import base64
import binascii
import hmac
import logging
import re
import secrets
import time
from pathlib import Path
from typing import Iterator

from fastapi import Depends, FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import breaker, budget, jobs, service, storage, telemetry
from .models import EditIn, HealthOut, RunOut, RunParams
from .settings import ROOT, get

log = logging.getLogger("app.main")
STARTED = time.monotonic()
_RID = re.compile(r"^[A-Za-z0-9-]{1,40}$")


def create_app() -> FastAPI:
    s = get()
    telemetry.setup(s.log_file, s.log_level)
    interrupted = storage.init()
    log.info("app.start", extra={"settings": {k: v for k, v in s.public().items()
                                              if k in ("app_version", "llm_provider", "llm_model", "app_env")},
                                 "attempts": interrupted})
    app = FastAPI(title="Нівелір-помічник", version=s.app_version,
                  description="Польовий журнал нівелювання → перевірений хід. Контракти: docs/api.md")
    if s.cors_origins:
        app.add_middleware(CORSMiddleware, allow_origins=list(s.cors_origins), allow_methods=["GET", "POST", "PUT"],
                           allow_headers=["Content-Type", "Authorization", "Idempotency-Key", "X-Request-ID"],
                           allow_credentials=True)
    _routes(app)
    return app


# --- помилки ------------------------------------------------------------------------

def _error(err: service.ServiceError) -> JSONResponse:
    rid = telemetry.request_id_var.get()
    headers = {}
    if err.retry_after:
        headers["Retry-After"] = str(max(1, round(err.retry_after)))
    return JSONResponse({"error": err.info(rid)}, status_code=err.status, headers=headers)


def _owner(request: Request) -> str:
    return request.state.owner


def _require_access(request: Request, authorization: str | None = Header(default=None)) -> None:
    token = get().access_token
    if not token:
        return
    given = ""
    if authorization and authorization.lower().startswith("bearer "):
        given = authorization[7:].strip()
    given = given or request.cookies.get("nv_token", "")
    if not hmac.compare_digest(given.encode(), token.encode()):
        raise service.ServiceError("forbidden", "Потрібен код доступу. Введіть його на сторінці.")


class RunIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str | None = Field(default=None, max_length=200_000)
    image_base64: str | None = Field(default=None, max_length=12_000_000)
    image_type: str | None = Field(default=None, max_length=40)
    params: RunParams = Field(default_factory=RunParams)


class ConfirmIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int | None = None


class LoginIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(min_length=1, max_length=200)


def _out(run: dict) -> dict:
    keep = set(RunOut.model_fields)
    return RunOut(**{k: v for k, v in run.items() if k in keep}).model_dump()


def _routes(app: FastAPI) -> None:
    @app.middleware("http")
    async def request_context(request: Request, call_next):
        incoming = request.headers.get("x-request-id", "")
        rid = incoming if _RID.match(incoming) else telemetry.new_request_id()
        token = telemetry.request_id_var.set(rid)
        owner = request.cookies.get("nv_owner", "")
        new_owner = not re.match(r"^[a-f0-9]{24}$", owner)
        request.state.owner = secrets.token_hex(12) if new_owner else owner
        t0 = time.monotonic()
        try:
            response = await call_next(request)
        finally:
            telemetry.request_id_var.reset(token)
        response.headers["X-Request-ID"] = rid
        if new_owner:
            response.set_cookie("nv_owner", request.state.owner, httponly=True, samesite="lax",
                                secure=get().app_env == "prod", max_age=3600 * 24 * 365)
        level = logging.DEBUG if request.method == "GET" and response.status_code < 400 else logging.INFO
        log.log(level, "http.request", extra={"request_id": rid, "method": request.method,
                                              "path": request.url.path, "status_code": response.status_code,
                                              "duration_s": round(time.monotonic() - t0, 3)})
        return response

    @app.exception_handler(service.ServiceError)
    async def on_service_error(request: Request, exc: service.ServiceError):
        return _error(exc)

    @app.exception_handler(RequestValidationError)
    async def on_validation(request: Request, exc: RequestValidationError):
        fields = [{"field": ".".join(str(p) for p in e["loc"] if p != "body"), "message": e["msg"]}
                  for e in exc.errors()[:10]]
        return _error(service.ServiceError("validation", "Дані форми не пройшли перевірку.", fields=fields))

    @app.exception_handler(StarletteHTTPException)
    async def on_http(request: Request, exc: StarletteHTTPException):
        kind = "not_found" if exc.status_code == 404 else "bad_request" if exc.status_code < 500 else "internal"
        err = service.ServiceError(kind, "Маршрут не знайдено." if exc.status_code == 404 else "Запит не прийнято.")
        resp = _error(err)
        resp.status_code = exc.status_code
        return resp

    @app.exception_handler(Exception)
    async def on_unhandled(request: Request, exc: Exception):
        log.exception("http.internal", extra={"error_type": type(exc).__name__})
        return _error(service.ServiceError("internal", "Внутрішня помилка сервера. Повідомте ідентифікатор запиту."))

    # --- службові ------------------------------------------------------------------

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    def page() -> str:
        return (ROOT / "web" / "index.html").read_text(encoding="utf-8")

    @app.get("/static/{name}", include_in_schema=False)
    def static(name: str):
        if not re.match(r"^[a-z0-9_.-]+\.(js|css|png|jpg|svg)$", name):
            raise service.ServiceError("not_found", "Файл не знайдено.")
        path = ROOT / "web" / name
        if not path.exists():
            raise service.ServiceError("not_found", "Файл не знайдено.")
        media = {"js": "text/javascript", "css": "text/css", "png": "image/png", "jpg": "image/jpeg",
                 "svg": "image/svg+xml"}[name.rsplit(".", 1)[1]]
        return PlainTextResponse(path.read_bytes(), media_type=media)

    @app.get("/api/health", response_model=HealthOut)
    def health() -> dict:
        """Стан без виклику моделі й без ключа: платформа опитує його часто."""
        s = get()
        store = storage.health()
        brk = breaker.snapshot()
        degraded = store != "ok" or any(b["state"] == "open" for b in brk.values())
        return {"status": "degraded" if degraded else "ok", "version": s.app_version, "provider": s.llm_provider,
                "model": s.model_name, "mode": s.mode, "storage": store,
                "extra": {"ocr": "ready" if s.ocr_enabled and s.ai_enabled else "disabled",
                          "ocr_model": s.ocr_model or s.model_name, "rules_parser": "ready",
                          "prompt_versions": _prompt_versions()},
                "breakers": brk, "budget": budget.status(), "uptime_s": int(time.monotonic() - STARTED)}

    @app.get("/api/config")
    def config() -> dict:
        s = get()
        return {"limits": service.limits_public(), "access_protected": bool(s.access_token), "mode": s.mode,
                "provider": s.llm_provider, "model": s.model_name, "version": s.app_version}

    @app.post("/api/login")
    def login(payload: LoginIn):
        token = get().access_token
        if not token or not hmac.compare_digest(payload.token.encode(), token.encode()):
            raise service.ServiceError("forbidden", "Код доступу не підходить.")
        resp = JSONResponse({"ok": True})
        resp.set_cookie("nv_token", payload.token, httponly=True, samesite="lax", secure=get().app_env == "prod",
                        max_age=3600 * 24 * 30)
        return resp

    # --- ходи ----------------------------------------------------------------------

    guard = [Depends(_require_access)]

    @app.post("/api/runs", status_code=202, dependencies=guard)
    def create_run(payload: RunIn, request: Request,
                   idempotency_key: str | None = Header(default=None, max_length=80)) -> JSONResponse:
        image = None
        if payload.image_base64:
            try:
                image = base64.b64decode(payload.image_base64.split(",", 1)[-1], validate=True)
            except (binascii.Error, ValueError):
                raise service.ServiceError("validation", "Файл пошкоджений (не вдалося декодувати).",
                                           fields=[{"field": "image", "message": "Файл пошкоджений."}]) from None
        run, created = service.submit(_owner(request), text=payload.text, image=image, image_type=payload.image_type,
                                      params=payload.params, idem_key=idempotency_key,
                                      request_id=telemetry.request_id_var.get())
        return JSONResponse(_out(run), status_code=202 if created else 200)

    @app.get("/api/runs", dependencies=guard)
    def list_runs(request: Request) -> list[dict]:
        return [_out(r) for r in storage.list_runs(_owner(request))]

    @app.get("/api/runs/{run_id}", dependencies=guard)
    def get_run(run_id: str, request: Request) -> dict:
        return _out(service.get_run(_owner(request), run_id))

    @app.get("/api/runs/{run_id}/events", dependencies=guard)
    def run_events(run_id: str, request: Request, since: int = 0) -> StreamingResponse:
        run = service.get_run(_owner(request), run_id)

        def stream() -> Iterator[str]:
            import json
            if run["status"] in ("done", "failed", "cancelled") and not jobs.events(run_id):
                yield f"event: {run['status']}\ndata: {json.dumps({'status': run['status']})}\n\n"
                return
            for item in jobs.subscribe(run_id, since=since):
                if item is None:
                    yield ": keep-alive\n\n"
                    continue
                yield f"id: {item['seq']}\nevent: {item['event']}\ndata: {json.dumps(item['data'], ensure_ascii=False)}\n\n"

        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.post("/api/runs/{run_id}/cancel", dependencies=guard)
    def cancel(run_id: str, request: Request) -> dict:
        return _out(service.cancel(_owner(request), run_id))

    @app.put("/api/runs/{run_id}/stations", dependencies=guard)
    def edit(run_id: str, payload: EditIn, request: Request) -> dict:
        return _out(service.edit(_owner(request), run_id, payload))

    @app.post("/api/runs/{run_id}/confirm", dependencies=guard)
    def confirm(run_id: str, request: Request, payload: ConfirmIn | None = None) -> dict:
        return _out(service.confirm(_owner(request), run_id, payload.version if payload else None))

    @app.post("/api/runs/{run_id}/rerun", status_code=202, dependencies=guard)
    def rerun(run_id: str, request: Request) -> dict:
        return _out(service.rerun(_owner(request), run_id, telemetry.request_id_var.get()))

    @app.get("/api/runs/{run_id}/export.csv", dependencies=guard)
    def export(run_id: str, request: Request) -> PlainTextResponse:
        body = service.export_csv(_owner(request), run_id)
        return PlainTextResponse("﻿" + body, media_type="text/csv; charset=utf-8",
                                 headers={"Content-Disposition": f'attachment; filename="hid-{run_id}.csv"'})


def _prompt_versions() -> dict:
    from . import prompts
    try:
        return {name: prompts.load(name).full_version for name in ("parse", "ocr")}
    except Exception:  # noqa: BLE001
        return {}

