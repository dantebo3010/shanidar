"""Shared test setup."""
import pytest


@pytest.fixture(autouse=True)
def _isolated_runner_store(tmp_path_factory, monkeypatch):
    """Never let a test see (or download into) the real ~/.shanidar/models of the PC running the tests: a real
    downloaded model would otherwise change which engine a job uses."""
    from shanidar.runner import engine, store
    monkeypatch.setattr(store, "HOME", tmp_path_factory.mktemp("runner-home"))
    monkeypatch.setattr(engine, "_ENGINE", None)
