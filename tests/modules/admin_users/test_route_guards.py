"""Every admin endpoint is guarded: by a module's tick (`allow`, admin_users/permissions.py) or by
the Admin role (System management). A new admin endpoint without either fails here, so nobody
forgets to add its tick."""

from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute

from app.main import app

# Any logged-in admin, whatever their role: about themselves only.
OPEN_TO_EVERY_ADMIN = {"/api/v1/admin/me", "/api/v1/admin/auth/change-password"}


def _calls(dependant: Dependant) -> set[str]:
    names = set()
    for sub in dependant.dependencies:
        names.add(getattr(sub.call, "__name__", ""))
        names |= _calls(sub)
    return names


def test_every_admin_endpoint_has_a_tick_or_needs_the_admin_role() -> None:
    unguarded = []
    for route in app.routes:
        if not isinstance(route, APIRoute) or "/admin" not in route.path:
            continue
        calls = _calls(route.dependant)
        if "current_admin" not in calls:
            continue  # logins and set-password: no admin yet
        if route.path in OPEN_TO_EVERY_ADMIN:
            continue
        if "current_full_admin" in calls or any(c.startswith("allow_") for c in calls):
            continue
        unguarded.append(f"{sorted(route.methods)} {route.path}")
    assert unguarded == []
