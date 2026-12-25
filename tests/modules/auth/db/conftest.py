"""Login tests on a real Postgres: the same fixtures as tests/integration. Opt in with
RUN_DB_TESTS=1."""

from tests.integration.conftest import *  # noqa: F403
from tests.integration.test_sessions import admin, member, user  # noqa: F401
