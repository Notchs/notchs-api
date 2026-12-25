"""reviewer permissions

Team roles (team decision, 25 Dec 2026): every admin endpoint now checks a tick (module.action,
app/modules/admin_users/permissions.py). `admin_role_permissions` has been empty since 0012, so
the built-in Reviewer role gets the ticks for exactly what reviewers could already do, and nobody
notices a change: see every module but the audit log, approve or reject bill claims and rewards,
and remove a Notch. Data only: no table or column changes. Admin needs no rows (it has
everything). Going down removes these rows; ticks added later in the Roles editor stay.

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-25 12:00:00

"""

from collections.abc import Sequence

from alembic import op

revision: str = '0017'
down_revision: str | None = '0016'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

REVIEWER = (
    'dashboard.view',
    'venue_applications.view',
    'venues.view',
    'notchs.view',
    'notchs.delete',
    'customers.view',
    'claims.view',
    'claims.edit',
    'rewards.view',
    'rewards.edit',
    'tags.view',
)
# The built-in Reviewer (0012): not the owner role, named Reviewer.
_ROLE = "SELECT id FROM admin_roles WHERE NOT is_owner AND lower(name) = 'reviewer'"
_KEYS = ", ".join(f"('{key}')" for key in REVIEWER)


def upgrade() -> None:
    op.execute(
        "INSERT INTO admin_role_permissions (role_id, permission) "
        f"SELECT role.id, keys.permission FROM ({_ROLE}) AS role "
        f"CROSS JOIN (VALUES {_KEYS}) AS keys (permission) "
        "ON CONFLICT DO NOTHING"
    )


def downgrade() -> None:
    op.execute(
        f"DELETE FROM admin_role_permissions WHERE role_id IN ({_ROLE}) "
        f"AND permission IN ({', '.join(f"'{key}'" for key in REVIEWER)})"
    )
