import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware

from app.api.v1 import router as v1_router
from app.core import db
from app.core.config import get_settings
from app.core.errors import install_error_handlers
from app.core.ratelimit import RateLimitMiddleware
from app.core.unhandled import UnhandledErrorMiddleware
from app.ingest import live

log = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI):
    settings = get_settings()
    if settings.dev_auth_role and not settings.dev_auth_allowed:
        log.warning("DEV_AUTH_ROLE is set but ignored because APP_ENV=%s", settings.app_env)
    refresher = live.start() if settings.live_jobs and settings.app_env != "test" else None
    yield
    if refresher:
        refresher.cancel()
    await db.dispose()


app = FastAPI(title="Smart Analysis Road API", version="0.2.0", lifespan=lifespan)

# Last added runs first: CORS -> UnhandledError -> RateLimit -> routes. UnhandledError must sit
# inside CORS so a 500 still carries the CORS headers the browser needs to read it.
app.add_middleware(RateLimitMiddleware)
app.add_middleware(UnhandledErrorMiddleware)
app.add_middleware(GZipMiddleware, minimum_size=1000)  # GeoJSON shrinks 5-10x on the free tier's bandwidth
app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().cors_origins,
    allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
    expose_headers=["Retry-After", "Content-Disposition"],
)
install_error_handlers(app)
app.include_router(v1_router)
