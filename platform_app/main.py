"""Single public entry point. Run with: uvicorn platform_app.main:app."""
import asyncio
import logging
import os
import sys
from contextlib import suppress
from pathlib import Path

from dotenv import load_dotenv
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")
sys.path.insert(0, str(ROOT / "Socratic-Chat/backend"))

from app import settings  # noqa: E402
from app.main import app  # noqa: E402
from platform_app import store  # noqa: E402
from platform_app.lti import router as lti_router  # noqa: E402
from platform_app.lti11 import router as lti11_router  # noqa: E402
from platform_app.routes import router  # noqa: E402
from app.instructor.objectives import router as objectives_router  # noqa: E402

# Preserve existing authentication, administration, courses, and document APIs.
# Register the platform routes before the legacy frontend's catch-all mount.
legacy_frontend = app.router.routes.pop()
app.title = "ClubALL Learning Platform"
app.include_router(router)
from platform_app.workspace import router as workspace_router
app.include_router(workspace_router)
app.include_router(objectives_router)
from platform_app.reflection_analysis import router as reflection_analysis_router

app.include_router(reflection_analysis_router)
app.include_router(lti_router)
app.include_router(lti11_router)

from app.monitoring.pipeline_diagnostics import enabled as pipeline_logs_enabled

if pipeline_logs_enabled():
    from app.monitoring.pipeline_logs import router as pipeline_logs_router
    app.include_router(pipeline_logs_router)


@app.on_event("startup")
def initialize_platform():
    if not settings.DATABASE_URL:
        raise RuntimeError("DATABASE_URL is required by the shared platform.")
    if not settings.AUTH_SESSION_SECRET or not os.getenv("PLATFORM_SERVICE_TOKEN"):
        raise RuntimeError("Set AUTH_SESSION_SECRET and PLATFORM_SERVICE_TOKEN before starting the shared platform.")
    store.migrate()


async def purge_assignment_bin():
    while True:
        try:
            while await asyncio.to_thread(store.purge_expired_assignments) == store.ASSIGNMENT_PURGE_BATCH:
                await asyncio.sleep(0)
        except Exception:
            logging.getLogger(__name__).exception("Could not empty expired assignments from the Bin")
        await asyncio.sleep(60)


@app.on_event("startup")
async def start_assignment_bin_cleanup():
    app.state.assignment_bin_cleanup = asyncio.create_task(purge_assignment_bin())


@app.on_event("shutdown")
async def stop_assignment_bin_cleanup():
    task = app.state.assignment_bin_cleanup
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task


@app.middleware("http")
async def platform_security(request, call_next):
    if request.headers.get("x-user-id"):
        return JSONResponse({"detail": "Use a signed login session."}, status_code=401)
    if request.url.path == "/platform" or (
        request.url.path.startswith("/platform/")
        and not request.url.path.startswith("/platform/assets/")
    ):
        page = DIST / (
            "reflections.html"
            if request.url.path == "/platform/reflections.html"
            else "self-directed.html" if request.url.path == "/platform/self-directed.html" else "index.html"
        )
        if not page.exists():
            return Response(
                "Build the platform frontend: cd platform_frontend && npm install && npm run build",
                status_code=503,
            )
        return FileResponse(
            page,
            headers={
                "Cache-Control": "no-cache",
                "X-Content-Type-Options": "nosniff",
            },
        )
    response = await call_next(request)
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    elif request.url.path in {"/", "/index.html", "/app.js", "/styles.css", "/config.js"}:
        response.headers["Cache-Control"] = "no-cache"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.get("/config.js", include_in_schema=False)
def frontend_config():
    return Response('window.SOCRATIC_CONFIG = {API_BASE_URL: "", PLATFORM_URL: "/platform/"};', media_type="application/javascript")


DIST = ROOT / "platform_frontend/dist"
if (DIST / "assets").exists():
    app.mount("/platform/assets", StaticFiles(directory=DIST / "assets"), name="platform-assets")


@app.get("/platform", include_in_schema=False)
@app.get("/platform/{path:path}", include_in_schema=False)
def frontend(path: str = ""):
    page = DIST / (path if path in {"reflections.html", "self-directed.html"} else "index.html")
    if not page.exists():
        return Response("Build the platform frontend: cd platform_frontend && npm install && npm run build", status_code=503)
    return FileResponse(page, headers={"Cache-Control": "no-cache"})


app.router.routes.append(legacy_frontend)
