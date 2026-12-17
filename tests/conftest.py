"""Shared isolated fixtures. Every test gets a copied dataset and empty log."""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path
from typing import Any, Callable

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.data_store import DataStore  # noqa: E402
from app.main import create_app  # noqa: E402


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    target = tmp_path / "data"
    shutil.copytree(ROOT / "data", target)
    return target


@pytest.fixture
def log_path(tmp_path: Path) -> Path:
    return tmp_path / "actions_log.jsonl"


@pytest.fixture
def store(data_dir: Path, log_path: Path) -> DataStore:
    return DataStore(data_dir=data_dir, actions_log_path=log_path)


@pytest.fixture
def client(store: DataStore):
    with TestClient(create_app(store)) as test_client:
        yield test_client


@pytest.fixture
def call(client: TestClient) -> Callable[..., dict[str, Any]]:
    def _call(
        tool: str,
        caller_id: str | None = None,
        role: str | None = None,
        args: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {}
        if caller_id is not None:
            payload["caller_id"] = caller_id
        if role is not None:
            payload["role"] = role
        payload["args"] = {} if args is None else args
        response = client.post(f"/tools/{tool}", json=payload)
        assert response.status_code == 200
        return response.json()

    return _call


@pytest.fixture
def sample_calls() -> list[dict[str, Any]]:
    return json.loads((ROOT / "data" / "sample_calls.json").read_text(encoding="utf-8"))
