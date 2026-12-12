"""Run LearningLab's local gateway and learning services on loopback."""
import argparse
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import time

from dotenv import dotenv_values, load_dotenv

ROOT = Path(__file__).resolve().parents[1]
AUTH_KEYS = ("AUTH_SESSION_SECRET", "PLATFORM_SERVICE_TOKEN")


def port_is_open(port):
    with socket.socket() as connection:
        connection.settimeout(0.2)
        return connection.connect_ex(("127.0.0.1", port)) == 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--socratic-only", action="store_true", help="Start only the gateway and Socratic worker.")
    parser.add_argument("--pipeline-logs", action="store_true", help="Enable the local instructor Pipeline logs page.")
    parser.add_argument("--auth-env", type=Path, help="Use an existing local .env file for missing auth secrets.")
    args = parser.parse_args()

    load_dotenv(ROOT / ".env")
    env = os.environ.copy()
    if args.auth_env:
        if not args.auth_env.is_file():
            parser.error(f"Auth environment file does not exist: {args.auth_env}")
        auth_env = dotenv_values(args.auth_env)
        for key in AUTH_KEYS:
            if not env.get(key) and auth_env.get(key):
                env[key] = auth_env[key]

    required = ("DATABASE_URL", *AUTH_KEYS)
    if not args.socratic_only:
        required += ("REFLECTIONS_DATABASE_URL",)
    for key in required:
        if not env.get(key):
            raise SystemExit(f"Set {key} in .env first.")
    if not (ROOT / "platform_frontend/dist/index.html").is_file():
        raise SystemExit("Build the UI first: cd platform_frontend && npm ci && npm run build")

    if args.pipeline_logs:
        env["LOCAL_SOCRATIC_PIPELINE_LOGS"] = "true"

    services = [
        (ROOT, sys.executable, "platform_app.main:app", 8000,
         {**env, "SOCRATIC_URL": "http://127.0.0.1:8003", "SOCRATIC_SERVICE_MODE": "false"}),
        (ROOT, sys.executable, "app.socratic_service:app", 8003,
         {**env, "SOCRATIC_SERVICE_MODE": "true",
          "PYTHONPATH": os.pathsep.join(filter(None, (
              str(ROOT / "Socratic-Chat/backend"), str(ROOT), env.get("PYTHONPATH", ""),
          )))}),
    ]
    if not args.socratic_only:
        services.append(
            (ROOT / "reflections-app/backend", env.get("REFLECTIONS_PYTHON", sys.executable), "app.main:app", 8002,
             {**env, "DATABASE_URL": env["REFLECTIONS_DATABASE_URL"]})
        )
        if port_is_open(8100):
            print("Using the existing SDL service at http://127.0.0.1:8100", flush=True)
        else:
            services.append(
                (ROOT / "self-directed-learning/backend", env.get("SDL_PYTHON", sys.executable),
                 "app.main:app", 8100, env)
            )

    for _, _, _, port, _ in services:
        if port_is_open(port):
            raise SystemExit(f"Port {port} is already in use. Stop the existing preview before starting another.")

    stopping = False

    def stop(*_):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    processes = []
    try:
        for cwd, python, target, port, service_env in services:
            if stopping:
                break
            process = subprocess.Popen(
                [python, "-m", "uvicorn", target, "--host", "127.0.0.1", "--port", str(port)],
                cwd=cwd, env=service_env, start_new_session=True,
            )
            processes.append((port, process))
        print("LearningLab is opening at http://127.0.0.1:8000/platform/", flush=True)
        while not stopping:
            for port, process in processes:
                if process.poll() is not None:
                    raise SystemExit(f"Service on port {port} stopped (exit {process.returncode}).")
            time.sleep(0.25)
    finally:
        for _, process in processes:
            if process.poll() is None:
                process.terminate()
        for _, process in processes:
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


if __name__ == "__main__":
    main()
