"""Phase 3 scraper fields: scrape_tasks table, media_items scrape_attempted_at/error, match_source.

Revision ID: 0004_phase3_scraper_fields
Revises: 0003_add_baidu_netdisk_provider
Create Date: 2026-12-30 00:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004_phase3_scraper_fields"
down_revision: str | None = "0003_add_baidu_netdisk_provider"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CONSTRAINT_NAME = "ck_media_items_match_source_valid"
_OLD_CHECK = "match_source IN ('filename', 'nfo', 'tmdb', 'manual')"
_NEW_CHECK = "match_source IN ('filename', 'nfo', 'rule', 'llm', 'tmdb', 'manual')"


def upgrade() -> None:
    op.create_table(
        "scrape_tasks",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("library_id", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("total_items", sa.Integer(), nullable=False),
        sa.Column("processed_items", sa.Integer(), nullable=False),
        sa.Column("succeeded_items", sa.Integer(), nullable=False),
        sa.Column("failed_items", sa.Integer(), nullable=False),
        sa.Column("skipped_locked_items", sa.Integer(), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('pending', 'running', 'succeeded', 'failed')",
            name=op.f("ck_scrape_tasks_status_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["library_id"],
            ["libraries.id"],
            name=op.f("fk_scrape_tasks_library_id_libraries"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_scrape_tasks")),
    )
    op.create_index(
        op.f("ix_scrape_tasks_library_id"),
        "scrape_tasks",
        ["library_id"],
        unique=False,
    )

    bind = op.get_bind()
    if bind.dialect.name == "sqlite":
        with op.batch_alter_table("media_items", schema=None, recreate="always") as batch_op:
            batch_op.add_column(
                sa.Column("scrape_attempted_at", sa.DateTime(timezone=True), nullable=True)
            )
            batch_op.add_column(sa.Column("scrape_error", sa.Text(), nullable=True))
            batch_op.drop_constraint(op.f(_CONSTRAINT_NAME), type_="check")
            batch_op.create_check_constraint(op.f(_CONSTRAINT_NAME), _NEW_CHECK)
    else:
        op.add_column(
            "media_items",
            sa.Column("scrape_attempted_at", sa.DateTime(timezone=True), nullable=True),
        )
        op.add_column(
            "media_items",
            sa.Column("scrape_error", sa.Text(), nullable=True),
        )
        op.drop_constraint(op.f(_CONSTRAINT_NAME), "media_items", type_="check")
        op.create_check_constraint(op.f(_CONSTRAINT_NAME), "media_items", _NEW_CHECK)


def downgrade() -> None:
    op.execute(
        sa.text(
            "UPDATE media_items "
            "SET match_source = CASE WHEN tmdb_id IS NOT NULL THEN 'tmdb' ELSE 'filename' END "
            "WHERE match_source IN ('rule', 'llm')"
        )
    )
    bind = op.get_bind()
    if bind.dialect.name == "sqlite":
        with op.batch_alter_table("media_items", schema=None, recreate="always") as batch_op:
            batch_op.drop_constraint(op.f(_CONSTRAINT_NAME), type_="check")
            batch_op.create_check_constraint(op.f(_CONSTRAINT_NAME), _OLD_CHECK)
            batch_op.drop_column("scrape_error")
            batch_op.drop_column("scrape_attempted_at")
    else:
        op.drop_constraint(op.f(_CONSTRAINT_NAME), "media_items", type_="check")
        op.create_check_constraint(op.f(_CONSTRAINT_NAME), "media_items", _OLD_CHECK)
        op.drop_column("media_items", "scrape_error")
        op.drop_column("media_items", "scrape_attempted_at")

    op.drop_index(op.f("ix_scrape_tasks_library_id"), table_name="scrape_tasks")
    op.drop_table("scrape_tasks")
