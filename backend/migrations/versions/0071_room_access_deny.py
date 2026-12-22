"""Кому вход в комнату закрыт; кто может входить в комнаты группы и кому вход в них закрыт.

Revision ID: 0071
Revises: 0070
"""

import sqlalchemy as sa
from alembic import op

revision = "0071"
down_revision = "0070"
branch_labels = None
depends_on = None


def _pk():
    return sa.Column("id", sa.BigInteger().with_variant(sa.Integer(), "sqlite"), primary_key=True, autoincrement=True)


def upgrade() -> None:
    op.create_table(
        "room_deny",
        _pk(),
        sa.Column("room_id", sa.Uuid(), sa.ForeignKey("rooms.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("subject_type", sa.String(10), nullable=False),
        sa.Column("subject_ref", sa.String(512), nullable=False),
        sa.Column("display_name", sa.String(300)),
        sa.UniqueConstraint("room_id", "subject_type", "subject_ref", name="uq_room_deny_subject"),
    )
    op.create_table(
        "room_group_access",
        _pk(),
        sa.Column("group_id", sa.Uuid(), sa.ForeignKey("room_groups.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("effect", sa.String(5), nullable=False),
        sa.Column("subject_type", sa.String(10), nullable=False),
        sa.Column("subject_ref", sa.String(512), nullable=False),
        sa.Column("display_name", sa.String(300)),
        sa.UniqueConstraint("group_id", "effect", "subject_type", "subject_ref", name="uq_room_group_access"),
    )


def downgrade() -> None:
    op.drop_table("room_group_access")
    op.drop_table("room_deny")
