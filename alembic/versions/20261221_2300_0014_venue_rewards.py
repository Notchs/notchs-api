"""venue rewards

Rewards at each place, step 1 (team decisions, 21 Dec 2026):
- rewards: the free items a venue offers for points earned there (`RWD-` codes). The venue
  suggests one (`pending`), the Notchs team approves it (`live`, off until the venue switches it
  on) or turns it down with a note (`rejected`). Nothing is deleted.
- venues.rewards_enabled: off until the team switches rewards on for the venue.
- venues.rewards_requested_at: when the venue asked for rewards ("Ask for early access").
No rows are changed. Adding a column with a constant default does not rewrite `venues`.
`notchs_app` gets its rights on the new table from the default privileges (see 0001).

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-21 23:00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "rewards",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("reward_code", sa.String(length=12), nullable=False),
        sa.Column("venue_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=60), nullable=False),
        sa.Column("points_needed", sa.Integer(), nullable=False),
        sa.Column("cost_rupees", sa.Integer(), nullable=True),
        sa.Column("daily_limit", sa.Integer(), nullable=True),
        sa.Column("note", sa.String(length=300), nullable=True),
        sa.Column("status", sa.String(length=10), server_default="pending", nullable=False),
        sa.Column("is_on", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("switched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reviewed_by_admin_id", sa.Uuid(), nullable=True),
        sa.Column("review_note", sa.String(length=300), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'live', 'rejected')", name=op.f("ck_rewards_status_valid")
        ),
        sa.CheckConstraint(
            "points_needed IN (30, 50, 80, 100, 150)", name=op.f("ck_rewards_points_needed_valid")
        ),
        sa.CheckConstraint(
            "cost_rupees BETWEEN 0 AND 99999", name=op.f("ck_rewards_cost_rupees_range")
        ),
        sa.CheckConstraint(
            "daily_limit BETWEEN 1 AND 9999", name=op.f("ck_rewards_daily_limit_range")
        ),
        sa.CheckConstraint(
            "status = 'live' OR NOT is_on", name=op.f("ck_rewards_on_only_when_live")
        ),
        sa.CheckConstraint(
            "(status = 'rejected') = (review_note IS NOT NULL)",
            name=op.f("ck_rewards_review_note_when_rejected"),
        ),
        sa.ForeignKeyConstraint(
            ["venue_id"],
            ["venues.id"],
            name=op.f("fk_rewards_venue_id_venues"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["reviewed_by_admin_id"],
            ["admin_users.id"],
            name=op.f("fk_rewards_reviewed_by_admin_id_admin_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_rewards")),
        sa.UniqueConstraint("reward_code", name=op.f("uq_rewards_reward_code")),
    )
    op.create_index("ix_rewards_venue_id_status", "rewards", ["venue_id", "status"])
    op.add_column(
        "venues",
        sa.Column("rewards_enabled", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.add_column(
        "venues", sa.Column("rewards_requested_at", sa.DateTime(timezone=True), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("venues", "rewards_requested_at")
    op.drop_column("venues", "rewards_enabled")
    op.drop_index("ix_rewards_venue_id_status", table_name="rewards")
    op.drop_table("rewards")
