from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from mlc.agent.dashboard_route import DASHBOARD_DIR

PHONE_DIR = Path(__file__).with_name("phone")


def add_phone(app: FastAPI) -> None:
    app.mount("/app/shared", StaticFiles(directory=DASHBOARD_DIR), name="shared")
    app.mount("/app", StaticFiles(directory=PHONE_DIR, html=True), name="phone")
