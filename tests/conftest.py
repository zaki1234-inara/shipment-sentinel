from datetime import datetime, timezone

import pytest

from sentinel.config import load_config
from sentinel.sample_data import generate
from sentinel.storage import connect

AS_OF = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def as_of():
    return AS_OF


@pytest.fixture
def cfg():
    return load_config()


@pytest.fixture
def feeds(tmp_path):
    out = tmp_path / "raw"
    generate(out, AS_OF, count=300, seed=11)
    return out


@pytest.fixture
def conn(tmp_path):
    c = connect(tmp_path / "test.db")
    yield c
    c.close()
