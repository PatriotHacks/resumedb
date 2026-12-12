import pytest

from app import create_app
from app.data import get_store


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


def as_role(client, role):
    """Switch the preview role for this test client."""
    client.post("/preview-role", data={"role": role})
    return client
