import logging
import sys
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.config import settings
from app.router import router
from app.database import close_db
from app.ai_client import close_client
from app.search import close_search_client
from app.dns_doh import install_doh_fallback

logger = logging.getLogger(__name__)


def _setup_logging() -> None:
    fmt = "[%(asctime)s] %(levelname)-7s %(name)s | %(message)s"
    datefmt = "%H:%M:%S"

    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter(fmt, datefmt=datefmt))

    app_level = logging.DEBUG if settings.debug else logging.INFO
    for name in ("app", "app.ai_client", "app.prompt_builder", "app.router", "app.search", "app.dns_doh"):
        lg = logging.getLogger(name)
        lg.setLevel(app_level)
        lg.handlers.clear()
        lg.addHandler(handler)
        lg.propagate = False

    for name in ("httpx", "httpcore", "aiosqlite"):
        logging.getLogger(name).setLevel(logging.WARNING)


@asynccontextmanager
async def lifespan(app: FastAPI):
    _setup_logging()
    if settings.doh_fallback:
        install_doh_fallback()
    logger = logging.getLogger("app.main")
    logger.info("Server starting (debug=%s, auth=%s)", settings.debug,
                "enabled" if settings.auth_token else "disabled")
    logger.info("AI model: %s @ %s", settings.ai_model, settings.ai_base_url)
    logger.info("Vision model: %s @ %s",
                settings.vision_model or f"{settings.ai_model} (shared)",
                settings.vision_base_url or settings.ai_base_url)
    logger.info("Web search (DeepSeek): %s (%s)",
                "enabled" if settings.web_search else "disabled",
                settings.deepseek_search_base_url)
    yield
    logger.info("Server shutting down")
    await close_search_client()
    await close_client()
    await close_db()


app = FastAPI(title="OCS AI Question Bank", version="2.0.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# Keep the existing public health and local-cache statistics endpoints.
@app.middleware("http")
async def auth_middleware(request: Request, call_next):
    path = request.url.path.rstrip("/")
    if path in ("/query", "/reload", "/flash-stats") and settings.auth_token:
        # Check token in headers (Authorization Bearer / X-Token), query params, or JSON body
        token = request.headers.get("x-token")
        if not token:
            auth_header = request.headers.get("authorization", "")
            if auth_header.lower().startswith("bearer "):
                token = auth_header[7:].strip()
        if not token:
            token = request.query_params.get("token")
        if not token and request.method == "POST":
            try:
                body = await request.body()
                import json
                data = json.loads(body)
                if isinstance(data, dict):
                    token = data.get("token")
            except Exception:
                pass

        if token != settings.auth_token:
            logger.warning("Auth rejected from %s", request.client)
            return JSONResponse(
                status_code=200,
                content={"code": 1, "data": None, "msg": "Invalid or missing token"},
            )

    return await call_next(request)


app.include_router(router)
