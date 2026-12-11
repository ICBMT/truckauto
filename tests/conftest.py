import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# Configure the app *before* it is imported anywhere.
_tmpdir = tempfile.mkdtemp(prefix="truckauto-tests-")
os.environ.update(
    DATABASE_URL=f"sqlite:///{_tmpdir}/test.db",
    AUTOMATION_ENABLED="false",
    ENABLE_DNS_CHECKS="false",       # deterministic: no network in unit tests
    ENVIRONMENT="development",
    DOT_BASE_URL="https://data.transportation.gov",
    DOT_APP_TOKEN="",
    CENSUS_DIR=f"{_tmpdir}/census",
    API_KEY="",
)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.config import settings  # noqa: E402
from app.database import Base, engine  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture()
def client():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def census_dir(tmp_path, monkeypatch):
    """Point the CSV provider at a temporary folder."""
    import app.services.providers.census_csv as cc
    monkeypatch.setattr(cc, "CENSUS_DIR", tmp_path)
    return tmp_path


@pytest.fixture()
def settings_obj():
    return settings


def pytest_sessionfinish(session, exitstatus):
    import shutil
    shutil.rmtree(_tmpdir, ignore_errors=True)
