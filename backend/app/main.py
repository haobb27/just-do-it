import json
import logging
import os
import time
from contextlib import asynccontextmanager
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException

from app.access import verify_access
from app.api import router
from app.config import get_settings
from app.database import get_engine
from app.errors import AppError
from app.schemas import ErrorEnvelope, HealthResponse
from app.services.auto_pipeline import start_auto_pipeline_task, stop_auto_pipeline_task

logging.basicConfig(level=get_settings().log_level, format="%(message)s")
logger = logging.getLogger("futurelens")
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    start_auto_pipeline_task()
    try:
        yield
    finally:
        await stop_auto_pipeline_task()


app = FastAPI(
    title="FutureLens API",
    version="0.1.0",
    description="AI industry news, evidence-aware event and impact analysis, scenario comparisons, and verifiable forecasts.",
    lifespan=lifespan,
    responses={
        code: {"model": ErrorEnvelope} for code in (400, 401, 403, 404, 409, 413, 422, 429, 500, 502, 503, 504)
    },
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().allowed_origins,
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["Content-Type", "X-LLM-Base-URL", "X-LLM-API-Key", "X-LLM-Model", "X-Team-Key"],
    allow_credentials=False,
)


def error_response(request: Request, status_code: int, code: str, message: str):
    return JSONResponse(
        status_code=status_code,
        content={
            "error": {
                "code": code,
                "message": message,
                "request_id": getattr(request.state, "request_id", "unknown"),
            }
        },
    )


@app.middleware("http")
async def request_log(request: Request, call_next):
    request.state.request_id = str(uuid4())
    start = time.perf_counter()
    try:
        settings = get_settings()
        verify_access(request, settings)
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            origin = request.headers.get("origin")
            fwd_host = request.headers.get("x-forwarded-host") or request.headers.get("host") or ""
            public_same_origin = (
                os.environ.get("FUTURELENS_PUBLIC_OPEN") == "1"
                and fwd_host
                and origin in {f"https://{fwd_host}", f"http://{fwd_host}"}
            )
            if origin and origin not in settings.allowed_origins and not public_same_origin:
                raise AppError("ORIGIN_FORBIDDEN", "不允许该网页来源发起写入请求。", 403)
            length = request.headers.get("content-length", "0")
            max_size = 512_000 if request.url.path == "/api/v1/forecast-datasets" else 16_384
            if not length.isdigit() or int(length) > max_size:
                raise AppError("REQUEST_TOO_LARGE", "请求体超过允许大小。", 413)
        response = await call_next(request)
    except AppError as exc:
        response = error_response(request, exc.status_code, exc.code, exc.message)
        if exc.status_code == 401:
            response.headers["WWW-Authenticate"] = 'Basic realm="FutureLens", charset="UTF-8"'
    except Exception as exc:
        logger.error(
            json.dumps(
                {
                    "event": "unhandled_error",
                    "request_id": request.state.request_id,
                    "type": type(exc).__name__,
                }
            )
        )
        response = error_response(
            request, 500, "INTERNAL_ERROR", "服务内部错误，请使用请求编号查看服务端日志。"
        )
    response.headers["X-Request-ID"] = request.state.request_id
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    logger.info(
        json.dumps(
            {
                "event": "http_request",
                "request_id": request.state.request_id,
                "method": request.method,
                "path": request.url.path,
                "status": response.status_code,
                "duration_ms": round((time.perf_counter() - start) * 1000),
            }
        )
    )
    return response


@app.exception_handler(AppError)
async def app_error(request: Request, exc: AppError):
    return error_response(request, exc.status_code, exc.code, exc.message)


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    if getattr(request.scope.get("route"), "name", "") in {"create_event_scenario", "edit_event_scenario"}:
        for err in exc.errors():
            if "conditions" not in err["loc"]:
                continue
            if err["type"] == "union_tag_invalid":
                return error_response(request, 422, "SCENARIO_INVALID_CONDITION", "不支持的条件类型，仅支持 occurrence 或 timing。")
            if "effective_on" in err["loc"]:
                return error_response(request, 422, "SCENARIO_INVALID_CONDITION", "请输入有效的 YYYY-MM-DD 日历日期。")
        if any("condition" in error["loc"] or "conditions" in error["loc"] for error in exc.errors()):
            return error_response(request, 422, "SCENARIO_INVALID_CONDITION", "请选择是否发生，或输入有效的假设日期（年-月-日）。")
        return error_response(request, 422, "SCENARIO_INVALID_INPUT", "请检查分支名称、关键变化编号或分支版本。")
    return error_response(
        request, 422, "VALIDATION_ERROR", "请求参数不符合接口格式，请参考 /docs 中的 Schema。"
    )


@app.exception_handler(SQLAlchemyError)
async def database_error(request: Request, exc: SQLAlchemyError):
    logger.error(
        json.dumps(
            {"event": "database_error", "request_id": request.state.request_id, "type": type(exc).__name__}
        )
    )
    return error_response(request, 503, "DATABASE_ERROR", "数据库暂不可用，请检查连接与迁移状态。")


@app.exception_handler(HTTPException)
async def http_error(request: Request, exc: HTTPException):
    return error_response(request, exc.status_code, "HTTP_ERROR", "请求的路由或方法不可用。")


@app.get("/health", response_model=HealthResponse)
def health():
    with get_engine().connect() as connection:
        connection.execute(text("SELECT 1"))
    return HealthResponse(status="ok", database="ok")


app.include_router(router)
