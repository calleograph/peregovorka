"""Сколько гость пробыл в звонке: материалы встречи — только тем, кто посидел и послушал.

Revision ID: 0072
Revises: 0071
"""

import sqlalchemy as sa
from alembic import op

revision = "0072"
down_revision = "0071"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("guest_participants", sa.Column("present_seconds", sa.Integer(), server_default=sa.text("0"), nullable=False))
    # прошлые встречи: последнее подключение гостя (ранние подключения до этой версии не учитывались)
    g = sa.table("guest_participants", sa.column("id"), sa.column("connected_at", sa.DateTime(timezone=True)), sa.column("left_at", sa.DateTime(timezone=True)),
                 sa.column("present_seconds", sa.Integer()))
    conn = op.get_bind()
    if conn.dialect.name == "postgresql":     # одним запросом: гостей за годы бывают сотни тысяч
        op.execute("UPDATE guest_participants SET present_seconds = GREATEST(0, EXTRACT(EPOCH FROM (left_at - connected_at))::int) "
                   "WHERE connected_at IS NOT NULL AND left_at IS NOT NULL")
        return
    rows = conn.execute(sa.select(g.c.id, g.c.connected_at, g.c.left_at).where(g.c.connected_at.is_not(None), g.c.left_at.is_not(None))).all()
    for rid, start, end in rows:
        conn.execute(g.update().where(g.c.id == rid).values(present_seconds=max(0, int((end - start).total_seconds()))))


def downgrade() -> None:
    op.drop_column("guest_participants", "present_seconds")
