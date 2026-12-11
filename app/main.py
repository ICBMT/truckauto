import logging
from pathlib import Path
from contextlib import asynccontextmanager
import asyncio

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse

from app.database import init_db
from app.routers import carriers, loads, calls, dashboard, settings as settings_router, fetch
from app.services.scheduler import scheduler_loop
from app.services import jobs

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    jobs.mark_orphans_stopped()
    task = asyncio.create_task(scheduler_loop())
    try:
        yield
    finally:
        jobs.cancel_all()
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, Exception):
            pass


app = FastAPI(
    title="TruckAuto — Dispatch & Carrier Intelligence",
    description=(
        "Carrier harvesting with an offline contactability risk engine: NANP structural "
        "analysis, carrier-registry health signals, and number-age decay modelling."
    ),
    version="2.0.0",
    lifespan=lifespan,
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


@app.get("/health")
def health():
    return {"status": "ok", "service": "truckauto", "version": "2.0.0"}


@app.exception_handler(404)
async def not_found(request, exc):
    if request.url.path.startswith("/api"):
        return JSONResponse({"detail": "Not found"}, status_code=404)
    return FileResponse(STATIC_DIR / "index.html")
