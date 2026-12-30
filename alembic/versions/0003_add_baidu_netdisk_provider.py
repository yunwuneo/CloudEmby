"""Add baidu_netdisk to drive_accounts provider_type CHECK constraint.

Revision ID: 0003_add_baidu_netdisk_provider
Revises: 0002_phase2_mount_schedule_and_115
Create Date: 2026-12-29 18:30:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0003_add_baidu_netdisk_provider"
down_revision: str | None = "0002_phase2_mount_schedule_and_115"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CONSTRAINT_NAME = "ck_drive_accounts_provider_type_valid"
_OLD_CHECK = "provider_type IN ('mock', 'openlist', '115_open')"
_NEW_CHECK = "provider_type IN ('mock', 'openlist', '115_open', 'baidu_netdisk')"


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "sqlite":
        with op.batch_alter_table("drive_accounts", schema=None) as batch_op:
            batch_op.drop_constraint(op.f(_CONSTRAINT_NAME), type_="check")
            batch_op.create_check_constraint(op.f(_CONSTRAINT_NAME), _NEW_CHECK)
    else:
        op.drop_constraint(op.f(_CONSTRAINT_NAME), "drive_accounts", type_="check")
        op.create_check_constraint(op.f(_CONSTRAINT_NAME), "drive_accounts", _NEW_CHECK)


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "sqlite":
        with op.batch_alter_table("drive_accounts", schema=None) as batch_op:
            batch_op.drop_constraint(op.f(_CONSTRAINT_NAME), type_="check")
            batch_op.create_check_constraint(op.f(_CONSTRAINT_NAME), _OLD_CHECK)
    else:
        op.drop_constraint(op.f(_CONSTRAINT_NAME), "drive_accounts", type_="check")
        op.create_check_constraint(op.f(_CONSTRAINT_NAME), "drive_accounts", _OLD_CHECK)
