"""Группы комнат на главной: владельцы и операторы, значок и цвет; комната ссылается на группу.

Revision ID: 0069
Revises: 0068
"""

import sqlalchemy as sa
from alembic import op

revision = "0069"
down_revision = "0068"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "room_groups",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("description", sa.String(500)),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("icon_kind", sa.String(10)),
        sa.Column("icon_key", sa.String(40)),
        sa.Column("icon_rev", sa.String(16)),
        sa.Column("icon_hue", sa.Integer()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "room_group_members",
        sa.Column("id", sa.BigInteger().with_variant(sa.Integer(), "sqlite"), primary_key=True, autoincrement=True),
        sa.Column("group_id", sa.Uuid(), sa.ForeignKey("room_groups.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("role", sa.String(10), nullable=False),
        sa.Column("subject_type", sa.String(10), nullable=False),
        sa.Column("subject_ref", sa.String(512), nullable=False),
        sa.Column("display_name", sa.String(300)),
        sa.UniqueConstraint("group_id", "subject_type", "subject_ref", name="uq_room_group_member"),
    )
    with op.batch_alter_table("rooms") as b:
        b.add_column(sa.Column("group_id", sa.Uuid(), nullable=True))
        b.create_foreign_key("fk_rooms_group_id", "room_groups", ["group_id"], ["id"], ondelete="SET NULL")
        b.create_index("ix_rooms_group_id", ["group_id"])


def downgrade() -> None:
    with op.batch_alter_table("rooms") as b:
        b.drop_index("ix_rooms_group_id")
        b.drop_constraint("fk_rooms_group_id", type_="foreignkey")
        b.drop_column("group_id")
    op.drop_table("room_group_members")
    op.drop_table("room_groups")
