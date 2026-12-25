"""session expired reason

Automatic logout (team decision, 25 Dec 2026): a login that went unused too long, or reached the
longest it may last, is revoked with the new reason `expired`. Only the CHECK on
`auth_tokens.revoke_reason` changes; no rows are changed on the way up. Going down, `expired`
rows become `logout` (the old list has no better word).

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-25 10:00:00

"""

from collections.abc import Sequence

from alembic import op

revision: str = '0016'
down_revision: str | None = '0015'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NAME = 'ck_auth_tokens_revoke_reason_valid'
BEFORE = ('logout', 'superseded', 'reuse_detected', 'password_changed', 'account_disabled', 'admin')
AFTER = (*BEFORE, 'expired')


def _in(values: Sequence[str]) -> str:
    return f"revoke_reason IN ({', '.join(f"'{v}'" for v in values)})"


def upgrade() -> None:
    op.drop_constraint(op.f(NAME), 'auth_tokens', type_='check')
    op.create_check_constraint(op.f(NAME), 'auth_tokens', _in(AFTER))


def downgrade() -> None:
    op.execute("UPDATE auth_tokens SET revoke_reason = 'logout' WHERE revoke_reason = 'expired'")
    op.drop_constraint(op.f(NAME), 'auth_tokens', type_='check')
    op.create_check_constraint(op.f(NAME), 'auth_tokens', _in(BEFORE))
