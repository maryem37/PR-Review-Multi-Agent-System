from collections.abc import Iterator

import pytest


@pytest.fixture
def empty_environment() -> Iterator[dict[str, str]]:
    yield {}
