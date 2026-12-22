"""A stale workflow save is refused, so nobody silently removes someone else's approval stop."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from syntra.api import app, runtime
from syntra.auth import require_clerk_user
from syntra.flow import default_flow_definition
from syntra.state import FlowConflict, StateStore


@pytest.fixture
def client(monkeypatch):
    store = StateStore()  # in memory: never touches the shared or live workflow
    store.save_flow("default", default_flow_definition().model_dump(mode="json"), base_version=None)
    monkeypatch.setattr(runtime, "state_store", store)
    app.dependency_overrides[require_clerk_user] = lambda: {"sub": "user_flow"}
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_stale_save_is_refused_and_the_stop_survives(client):
    mine = client.get("/api/flow").json()
    theirs = client.get("/api/flow").json()
    theirs["nodes"][0]["manual_checkpoint"] = True
    assert client.put("/api/flow", json=theirs).json()["version"] == mine["version"] + 1

    refused = client.put("/api/flow", json=mine)
    assert refused.status_code == 409
    latest = client.get("/api/flow").json()
    assert latest["nodes"][0]["manual_checkpoint"] is True

    # Saving on top of the latest version works.
    assert client.put("/api/flow", json={**mine, "version": latest["version"]}).status_code == 200


def test_save_must_say_which_version_it_edited(client):
    flow = client.get("/api/flow").json()
    del flow["version"]
    assert client.put("/api/flow", json=flow).status_code == 400


def test_only_one_of_many_simultaneous_saves_wins():
    store = StateStore()
    flow = default_flow_definition().model_dump(mode="json")
    store.save_flow("default", flow, base_version=None)

    def save(_):
        try:
            store.save_flow("default", flow, base_version=1)
            return True
        except FlowConflict:
            return False

    with ThreadPoolExecutor(8) as pool:
        assert list(pool.map(save, range(8))).count(True) == 1
