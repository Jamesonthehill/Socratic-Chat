"""Load both ASGI entry points in fresh interpreters after backend module moves."""
import os
from pathlib import Path
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("entrypoint", ["app.socratic_service:app", "platform_app.main:app"])
@pytest.mark.parametrize("logs_enabled", [False, True])
def test_asgi_entrypoint_loads_from_outside_repository(tmp_path, entrypoint, logs_enabled):
    env = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join((str(ROOT / "Socratic-Chat/backend"), str(ROOT))),
        "PYTHONDONTWRITEBYTECODE": "1",
        "LOCAL_SOCRATIC_PIPELINE_LOGS": "true" if logs_enabled else "false",
        "SOCRATIC_SERVICE_MODE": "true" if entrypoint.startswith("app.") else "false",
        "OPENAI_API_KEY": "test-only-unused",
        "GROQ_API_KEY": "test-only-unused",
        "AUTH_SESSION_SECRET": "test-only-worker-startup-session-secret",
        "PLATFORM_SERVICE_TOKEN": "test-only-worker-startup-service-secret",
        "DATABASE_URL": "postgresql://test:test@127.0.0.1:1/test",
    }
    program = r'''import importlib
from pathlib import Path
import sys
import uvicorn
entrypoint, logs_enabled = sys.argv[1], sys.argv[2] == "true"
config = uvicorn.Config(entrypoint, lifespan="off", log_level="error")
config.load()
module = importlib.import_module(entrypoint.split(":")[0])
paths = {getattr(route, "path", "") for route in module.app.routes}
if entrypoint.startswith("app."):
    assert Path(module.__file__).parent.name == "app"
    assert {"/health", "/internal/platform/message"} <= paths
else:
    assert "/api/platform/assignments" in paths
    assert {
        "/api/courses/{course_id}/socratic-setup/generate",
        "/api/courses/{course_id}/learning-objectives",
        "/api/courses/{course_id}/documents/{file_id}/learning-objectives/generate",
        "/api/courses/{course_id}/learning-objectives/{objective_id}",
    } <= paths
    assert ("/api/platform/pipeline-logs" in paths) == logs_enabled
print("ASGI entry point loaded successfully.")
'''
    result = subprocess.run(
        [sys.executable, "-c", program, entrypoint, "true" if logs_enabled else "false"],
        cwd=tmp_path, env=env, capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert "ASGI entry point loaded successfully." in result.stdout
