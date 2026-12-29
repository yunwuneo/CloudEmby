"""Phase 2 schema extensions: mount scan policies, scan task metadata, and dir NFO cache.

Revision ID: 0002_phase2_mount_schedule_and_115
Revises: 0001_initial_schema
Create Date: 2026-12-29 12:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_phase2_mount_schedule_and_115"
down_revision: str | None = "0001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Use in-place op.add_column / op.create_index only (never batch_alter_table)
    # so SQLite with PRAGMA foreign_keys=ON never rebuilds/drops parent tables.
    op.add_column(
        "library_mounts",
        sa.Column(
            "scan_mode",
            sa.String(length=16),
            nullable=False,
            server_default="full",
        ),
    )
    op.add_column(
        "library_mounts",
        sa.Column(
            "scan_interval_minutes",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
    )

    op.add_column(
        "scan_tasks",
        sa.Column(
            "scan_mode",
            sa.String(length=16),
            nullable=False,
            server_default="full",
        ),
    )
    op.add_column(
        "scan_tasks",
        sa.Column(
            "trigger_source",
            sa.String(length=16),
            nullable=False,
            server_default="manual",
        ),
    )
    op.add_column(
        "scan_tasks",
        sa.Column(
            "skipped_dirs",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
    )

    op.add_column(
        "drive_directories",
        sa.Column("dir_path_hash", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "drive_directories",
        sa.Column("nfo_files_json", sa.Text(), nullable=True),
    )
    op.create_index(
        "ix_drive_directories_account_path_hash",
        "drive_directories",
        ["drive_account_id", "dir_path_hash"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_drive_directories_account_path_hash", table_name="drive_directories")
    op.drop_column("drive_directories", "nfo_files_json")
    op.drop_column("drive_directories", "dir_path_hash")
    op.drop_column("scan_tasks", "skipped_dirs")
    op.drop_column("scan_tasks", "trigger_source")
    op.drop_column("scan_tasks", "scan_mode")
    op.drop_column("library_mounts", "scan_interval_minutes")
    op.drop_column("library_mounts", "scan_mode")
