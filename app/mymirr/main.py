"""MY MIRR 프로그램 시작점 (작업 M0-1).

실행: `uv run mymirr` → 브라우저에서 http://localhost:8100
factory 프로그램(app/main.py)을 불러오지 않는다 — 불러오면 factory DB가 열리기 때문.
"""

import uuid
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.errors import ERRORS, ErrorCode, error_payload
from app.core.logging import get_logger, setup_logging
from app.media.probe import WINDOWS_INSTALL_GUIDE, check_ffmpeg
from app.mymirr.config import MyMirrSettings, get_mymirr_settings
from app.mymirr.db import MirrDatabase
from app.web.templating import TEMPLATES_DIR as FACTORY_TEMPLATES_DIR

APP_NAME = "MY MIRR — COCOCHOI PRIVATE EDITION"
APP_VERSION = "0.1 (M0-1)"

# MY MIRR 화면을 먼저 찾고, 없으면 factory 공통 화면(오류 화면)을 쓴다
templates = Jinja2Templates(directory=[str(Path(__file__).parent / "templates"), str(FACTORY_TEMPLATES_DIR)])

_HTTP_STATUS_TO_CODE = {
    404: ErrorCode.NOT_FOUND,
    405: ErrorCode.METHOD_NOT_ALLOWED,
    422: ErrorCode.VALIDATION_ERROR,
}


def _error_response(request: Request, code: ErrorCode, detail: str = "", error_id: str | None = None):
    status = ERRORS[code].status
    payload = error_payload(code, detail, error_id)
    if request.url.path.startswith("/api/"):
        return JSONResponse(payload, status_code=status)
    return templates.TemplateResponse(
        request, "error.html", {"error": payload["error"], "app_name": APP_NAME}, status_code=status
    )


def create_app(settings: MyMirrSettings | None = None) -> FastAPI:
    settings = settings or get_mymirr_settings()
    settings.ensure_mymirr_storage()
    logger = setup_logging(settings.mymirr_logs_dir, settings.log_level)

    db = MirrDatabase(settings.mymirr_db_path)
    db.init()
    ffmpeg = check_ffmpeg(settings.ffmpeg_path, settings.ffprobe_path)

    app = FastAPI(title=APP_NAME, version=APP_VERSION)
    app.state.settings = settings
    app.state.db = db
    app.state.ffmpeg = ffmpeg
    log = get_logger("mymirr")

    def health_status() -> dict:
        ids = settings.blog_ids
        return {
            "status": "ok",
            "message": "정상",
            "app": APP_NAME,
            "version": APP_VERSION,
            "checks": {
                "storage": "정상" if settings.mymirr_writable() else "쓰기 불가",
                "db": "정상" if db.is_ok() else "연결 실패",
                "db_file": "storage/mymirr/mymirr.db (factory DB와 분리)",
                "ffmpeg": ffmpeg.label,
                "blog_ids": ", ".join(ids)
                if ids
                else "없음 (.env 의 MY_BLOG_IDS 에 내 블로그 아이디를 넣어 주세요)",
            },
        }

    @app.get("/api/health")
    def api_health() -> dict:
        return health_status()

    @app.get("/", response_class=HTMLResponse)
    def home(request: Request) -> HTMLResponse:
        return templates.TemplateResponse(
            request,
            "mymirr_home.html",
            {"health": health_status(), "ffmpeg": ffmpeg, "ffmpeg_guide": WINDOWS_INSTALL_GUIDE},
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_error(request: Request, exc: StarletteHTTPException):
        code = _HTTP_STATUS_TO_CODE.get(exc.status_code, ErrorCode.INTERNAL_ERROR)
        return _error_response(request, code, str(exc.detail or ""))

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(request: Request, exc: RequestValidationError):
        return _error_response(request, ErrorCode.VALIDATION_ERROR)

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception):
        error_id = uuid.uuid4().hex[:8]
        log.exception("[%s] 예상하지 못한 오류: %s %s", error_id, request.method, request.url.path)
        return _error_response(
            request, ErrorCode.INTERNAL_ERROR, f"오류 번호 {error_id}로 로그를 확인하세요.", error_id
        )

    logger.info("MY MIRR 시작 — 버전 %s, DB %s", APP_VERSION, settings.mymirr_db_path)
    return app


def run() -> None:
    """`uv run mymirr` 명령으로 서버를 켠다."""
    import sys

    import uvicorn

    for stream in (sys.stdout, sys.stderr):  # 윈도우 PowerShell에서 한글이 깨지지 않게
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    settings = get_mymirr_settings()
    url = f"http://localhost:{settings.mymirr_port}"
    print(f"\n  {APP_NAME} 실행 중 → 브라우저에서 {url} 을 여세요 (끄기: Ctrl + C)\n")
    uvicorn.run(create_app(settings), host=settings.host, port=settings.mymirr_port, reload=False)


if __name__ == "__main__":
    run()
