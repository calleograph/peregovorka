"""Архив ссылок на материалы выведенного хранилища (после переезда).

Таблица могла появиться раньше — её создавало временное исправление на стенде с той же схемой. Тогда она сохраняется вместе с партиями
и историей отмены: добавляются только недостающие индекс и тип JSONB. Откат удаляет только пустую таблицу (в ней прежние состояния файлов).

Revision ID: 0070
Revises: 0069
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0070"
down_revision = "0069"
branch_labels = None
depends_on = None

TABLE = "storage_material_archive"
INDEX = "ix_storage_material_archive_meeting_id"


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if not insp.has_table(TABLE):
        json = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")
        op.create_table(
            TABLE,
            sa.Column("kind", sa.String(48), primary_key=True),
            sa.Column("object_id", sa.Uuid(), primary_key=True),
            sa.Column("batch_id", sa.Uuid(), primary_key=True),
            sa.Column("meeting_id", sa.Uuid(), nullable=False),
            sa.Column("run_id", sa.Uuid(), nullable=False),
            sa.Column("info", json, nullable=False),
            sa.Column("actor", sa.String(300)),
            sa.Column("created_at", sa.DateTime(timezone=True)),
            sa.Column("undone_at", sa.DateTime(timezone=True)),
            sa.Column("undone_by", sa.String(300)),
        )
        op.create_index(INDEX, TABLE, ["meeting_id"])
        return
    if INDEX not in {i["name"] for i in insp.get_indexes(TABLE)}:
        op.create_index(INDEX, TABLE, ["meeting_id"])
    if bind.dialect.name == "postgresql":
        info = next(c for c in insp.get_columns(TABLE) if c["name"] == "info")
        if not isinstance(info["type"], postgresql.JSONB):
            op.execute(f"ALTER TABLE {TABLE} ALTER COLUMN info TYPE jsonb USING info::jsonb")


def downgrade() -> None:
    # с партиями таблица остаётся: в ней прежние состояния файлов, без неё отмена невозможна; прежняя версия таблицу просто не читает
    if not op.get_bind().execute(sa.text(f"SELECT 1 FROM {TABLE} LIMIT 1")).first():
        op.drop_index(INDEX, table_name=TABLE)
        op.drop_table(TABLE)
