"""venue role permissions

Venue roles (team decision, 25 Dec 2026): the Notchs team ticks what a venue login may do on the
venue site, module by module (app/modules/venues/permissions.py). One role covers every venue;
today that is `owner` (managers come in Phase 2). The new table holds the ticks, and the owner
starts with every one of them, so no venue loses anything on the day this ships.

The app role gets its rights on the new table from the migrator's default privileges (0001).

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-25 22:24:21.014706

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0018'
down_revision: str | None = '0017'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Everything an owner could already do (venues/permissions.py, as of this migration).
OWNER = (
    'insights.view',
    'profile.view',
    'profile.edit',
    'billing.view',
    'menu_tags.view',
    'menu_tags.edit',
    'counter_phone.view',
    'counter_phone.create',
    'counter_phone.edit',
    'counter_phone.delete',
    'rewards.view',
    'rewards.create',
    'rewards.edit',
    'redemptions.view',
    'redemptions.edit',
)


def upgrade() -> None:
    table = op.create_table('venue_role_permissions',
    sa.Column('role', sa.String(length=20), nullable=False),
    sa.Column('permission', sa.String(length=40), nullable=False),
    sa.CheckConstraint("role IN ('owner', 'manager')", name=op.f('ck_venue_role_permissions_role_valid')),
    sa.PrimaryKeyConstraint('role', 'permission', name=op.f('pk_venue_role_permissions'))
    )
    op.bulk_insert(table, [{'role': 'owner', 'permission': key} for key in OWNER])


def downgrade() -> None:
    op.drop_table('venue_role_permissions')
