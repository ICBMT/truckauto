import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.config import settings
from app.database import healthcheck, init_db
from app.logging_setup import configure_logging
from app.middleware import (
    ApiKeyMiddleware,
    RequestContextMiddleware,
    SecurityHeadersMiddleware,
)
from app.routers import calls, carriers, dashboard
from app.routers import fetch
from app.routers import loads
from app.routers import settings as settings_router
from app.services import jobs
from app.services.scheduler import scheduler_loop

configure_logging()
log = logging.getLogger("truckauto.app")

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"


@asynccontextmanager
async def lifespan(app: FastAPI):
    log.info("starting %s v%s (%s)", settings.app_name, settings.version, settings.environment)
    migration = init_db()
    if migration["columns"] or migration["indexes"]:
        log.info("schema upgraded: +%s columns, +%s indexes",
                 len(migration["columns"]), len(migration["indexes"]))

    ok, detail = healthcheck()
    if not ok:
        log.error("database unavailable at startup: %s", detail)

    jobs.mark_orphans_stopped()
    task = asyncio.create_task(scheduler_loop())

    log.info(
        "carrier source: US DOT Open Data portal %s (dataset %s) — no API key required",
        settings.dot_base_url, settings.dot_dataset_id,
    )

    try:
        yield
    finally:
        log.info("shutting down")
        jobs.cancel_all()
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, Exception):
            pass


app = FastAPI(
    title="TruckAuto — Carrier Harvest & Contactability",
    description=(
        "Harvests motor-carrier records from FMCSA's Company Census File, published as "
        "open data on the US DOT portal, and scores every contact route — phone and "
        "email — for whether it is still live and whether a human will respond."
    ),
    version=settings.version,
    docs_url=settings.docs_url,
    redoc_url=None,
    openapi_url="/openapi.json" if settings.enable_docs else None,
    lifespan=lifespan,
)

app.add_middleware(ApiKeyMiddleware)
app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(RequestContextMiddleware)

if settings.cors_origin_list:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "DELETE"],
        allow_headers=["*"],
    )

app.include_router(dashboard.router)
app.include_router(carriers.router)
app.include_router(loads.router)
app.include_router(calls.router)
app.include_router(fetch.router)
app.include_router(settings_router.router)

app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/healthz", tags=["ops"])
def healthz():
    """Liveness — is the process up?"""
    return {"status": "ok", "version": settings.version}


@app.get("/readyz", tags=["ops"])
def readyz():
    """Readiness — can we actually serve traffic?"""
    ok, detail = healthcheck()
    payload = {
        "status": "ready" if ok else "degraded",
        "database": detail,
        "data_source": {
            "provider": "dot_census",
            "base_url": settings.dot_base_url,
            "dataset_id": settings.dot_dataset_id,
            "requires_key": False,
        },
        "environment": settings.environment,
        "version": settings.version,
    }
    return JSONResponse(payload, status_code=200 if ok else 503)


@app.get("/health", include_in_schema=False)
def health_legacy():
    return healthz()


@app.exception_handler(404)
async def not_found(request, exc):
    if request.url.path.startswith("/api"):
        return JSONResponse({"detail": "Not found"}, status_code=404)
    return FileResponse(STATIC_DIR / "index.html")
