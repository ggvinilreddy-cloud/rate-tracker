import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import rate_core as core  # noqa: E402
from fake_api import FakeApi  # noqa: E402


@pytest.fixture
def api(tmp_path, monkeypatch):
    """Isolated data folder + fake network for every test."""
    monkeypatch.setattr(core, "BASE_DIR", tmp_path)
    fake = FakeApi()
    monkeypatch.setattr(core.requests, "get", fake.get)
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    core.clear_memory_cache()
    core.reset_status()
    yield fake
    core.clear_memory_cache()
