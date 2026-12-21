"""reward redemptions

Rewards at each place, step 2 (team decisions, 21 Dec 2026):
- reward_redemptions: one claim of a reward (`RDM-` codes). The customer taps Claim, their
  points at that place are locked and they get a 4-digit code for 10 minutes. Staff give the
  item (the points are spent) or reject it with a reason (the points come back). An unused code
  expires and its points come back; removing the customer's Notch there cancels it.
  Partial unique indexes keep one waiting code per customer per place, and make a code unique
  among a place's waiting codes. The counter's view (guest number, visit number, customer since,
  balance before) is fixed at claim time and never says who the customer is.
New table only; no rows are changed. `notchs_app` gets its rights from the default privileges
(see 0001).

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-22 01:00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0015'
down_revision: str | None = '0014'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

WAITING = sa.text("status = 'waiting'")


def upgrade() -> None:
    op.create_table(
        'reward_redemptions',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('redemption_code', sa.String(length=12), nullable=False),
        sa.Column('venue_id', sa.Uuid(), nullable=False),
        sa.Column('reward_id', sa.Uuid(), nullable=False),
        sa.Column('user_id', sa.Uuid(), nullable=False),
        sa.Column('code', sa.String(length=4), nullable=False),
        sa.Column('points', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(length=10), server_default='waiting', nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('guest_number', sa.Integer(), nullable=False),
        sa.Column('visit_number_here', sa.Integer(), nullable=False),
        sa.Column('customer_since', sa.Date(), nullable=False),
        sa.Column('balance_before', sa.Integer(), nullable=False),
        sa.Column('reject_reason', sa.String(length=14), nullable=True),
        sa.Column('closed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('decided_by_member_id', sa.Uuid(), nullable=True),
        sa.Column(
            'created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False
        ),
        sa.Column(
            'updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False
        ),
        sa.CheckConstraint(
            "status IN ('waiting', 'given', 'rejected', 'expired', 'cancelled')",
            name=op.f('ck_reward_redemptions_status_valid'),
        ),
        sa.CheckConstraint("code ~ '^[0-9]{4}$'", name=op.f('ck_reward_redemptions_code_format')),
        sa.CheckConstraint('points > 0', name=op.f('ck_reward_redemptions_points_positive')),
        sa.CheckConstraint(
            "reject_reason IS NULL OR "
            "reject_reason IN ('stock', 'person', 'changed_mind', 'other')",
            name=op.f('ck_reward_redemptions_reject_reason_valid'),
        ),
        sa.CheckConstraint(
            "(status = 'rejected') = (reject_reason IS NOT NULL)",
            name=op.f('ck_reward_redemptions_reason_when_rejected'),
        ),
        sa.CheckConstraint(
            "(status = 'waiting') = (closed_at IS NULL)",
            name=op.f('ck_reward_redemptions_closed_unless_waiting'),
        ),
        sa.ForeignKeyConstraint(
            ['venue_id'],
            ['venues.id'],
            name=op.f('fk_reward_redemptions_venue_id_venues'),
            ondelete='RESTRICT',
        ),
        sa.ForeignKeyConstraint(
            ['reward_id'],
            ['rewards.id'],
            name=op.f('fk_reward_redemptions_reward_id_rewards'),
            ondelete='RESTRICT',
        ),
        sa.ForeignKeyConstraint(
            ['user_id'],
            ['users.id'],
            name=op.f('fk_reward_redemptions_user_id_users'),
            ondelete='RESTRICT',
        ),
        sa.ForeignKeyConstraint(
            ['decided_by_member_id'],
            ['venue_members.id'],
            name=op.f('fk_reward_redemptions_decided_by_member_id_venue_members'),
            ondelete='SET NULL',
        ),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_reward_redemptions')),
        sa.UniqueConstraint('redemption_code', name=op.f('uq_reward_redemptions_redemption_code')),
    )
    op.create_index(
        'uq_reward_redemptions_waiting_customer',
        'reward_redemptions',
        ['user_id', 'venue_id'],
        unique=True,
        postgresql_where=WAITING,
    )
    op.create_index(
        'uq_reward_redemptions_waiting_code',
        'reward_redemptions',
        ['venue_id', 'code'],
        unique=True,
        postgresql_where=WAITING,
    )
    op.create_index(
        'ix_reward_redemptions_venue_id_created_at',
        'reward_redemptions',
        ['venue_id', 'created_at'],
    )
    op.create_index(
        'ix_reward_redemptions_reward_id_created_at',
        'reward_redemptions',
        ['reward_id', 'created_at'],
    )
    op.create_index(
        'ix_reward_redemptions_user_id_venue_id', 'reward_redemptions', ['user_id', 'venue_id']
    )


def downgrade() -> None:
    op.drop_index('ix_reward_redemptions_user_id_venue_id', table_name='reward_redemptions')
    op.drop_index('ix_reward_redemptions_reward_id_created_at', table_name='reward_redemptions')
    op.drop_index('ix_reward_redemptions_venue_id_created_at', table_name='reward_redemptions')
    op.drop_index('uq_reward_redemptions_waiting_code', table_name='reward_redemptions')
    op.drop_index('uq_reward_redemptions_waiting_customer', table_name='reward_redemptions')
    op.drop_table('reward_redemptions')
