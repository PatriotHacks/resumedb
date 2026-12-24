import re

import pytest

from app import create_app
from app.data import get_store
from app.matching_engine.process import stop_engines
from app.services.matching import forget_prepared


@pytest.fixture(autouse=True)
def _ai_switch_opted_in(monkeypatch, request):
    """External AI is fail-closed (off unless RESUMEDB_AI_ENABLED=true). Most tests predate that
    default and exercise the AI path with a fake key and a mocked network, so they opt in here.
    Tests of the default itself use the `ai_default` marker and see the variable unset."""
    monkeypatch.delenv("RESUMEDB_MATCH_FALLBACK_AI", raising=False)
    if request.node.get_closest_marker("ai_default"):
        monkeypatch.delenv("RESUMEDB_AI_ENABLED", raising=False)
    else:
        monkeypatch.setenv("RESUMEDB_AI_ENABLED", "true")


def pytest_configure(config):
    config.addinivalue_line("markers", "ai_default: run with RESUMEDB_AI_ENABLED unset (the fail-closed default)")


@pytest.fixture(autouse=True)
def _never_the_default_folder(monkeypatch, tmp_path):
    """instance/ belongs to whoever runs the app on this computer, and tests that run at once would share it."""
    monkeypatch.setenv("RESUMEDB_DATA_DIR", str(tmp_path / "default"))


@pytest.fixture(autouse=True)
def _nothing_prepared():
    """Tests reuse resume ids, and some replace the redaction. Nor does an engine process outlive its test."""
    forget_prepared()
    yield
    stop_engines()


@pytest.fixture
def app(tmp_path):
    """A fresh app with its own seeded mock store in a temp folder."""
    app = create_app({
        "TESTING": True,
        "SECRET_KEY": "test",
        "RESUMEDB_BACKEND": "mock",
        "RESUMEDB_DATA_DIR": str(tmp_path / "data"),
    })
    return app


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def store(app):
    with app.app_context():
        yield get_store()


def without_save_token(page):
    """A results page without the signed token for saving it, which has a new id and time on every run."""
    return re.sub(r'name="result" value="[^"]+"', "", page)


def as_role(client, role):
    """Switch the preview role for this test client."""
    client.post("/preview-role", data={"role": role})
    return client
