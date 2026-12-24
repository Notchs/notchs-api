"""Audit log tests on a real Postgres: the same fixtures as tests/integration (a test schema, a
rolled-back session, an in-memory Redis, the HTTP client). Opt in with RUN_DB_TESTS=1."""

from tests.integration.conftest import *  # noqa: F403
from tests.integration.test_admin import admin_cookies  # noqa: F401
from tests.integration.test_claims import overrides  # noqa: F401
from tests.integration.test_counter import owner  # noqa: F401
from tests.integration.test_scan_bot import bot_under_test, meta  # noqa: F401
