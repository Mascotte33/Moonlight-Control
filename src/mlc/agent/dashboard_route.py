from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from starlette.staticfiles import StaticFiles

DASHBOARD_DIR = Path(__file__).with_name("dashboard")


def mount_dashboard(app: FastAPI) -> None:
    app.mount("/dashboard", StaticFiles(directory=DASHBOARD_DIR, html=True), name="dashboard")
