"""Initial CloudEmby schema (13 core tables, cross-database SQLite & PostgreSQL).

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-29 00:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001_initial_schema"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "system_settings",
        sa.Column("key", sa.String(length=128), nullable=False),
        sa.Column("value", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("key", name=op.f("pk_system_settings")),
    )

    op.create_table(
        "users",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("username", sa.String(length=128), nullable=False),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column("is_admin", sa.Boolean(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
        sa.UniqueConstraint("username", name=op.f("uq_users_username")),
    )

    op.create_table(
        "user_tokens",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("user_id", sa.String(length=32), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("token_scope", sa.String(length=16), nullable=False),
        sa.Column("client_name", sa.String(length=128), nullable=True),
        sa.Column("device_name", sa.String(length=128), nullable=True),
        sa.Column("device_id", sa.String(length=255), nullable=True),
        sa.Column("app_version", sa.String(length=64), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "token_scope IN ('emby', 'admin')",
            name=op.f("ck_user_tokens_token_scope_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_user_tokens_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_user_tokens")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_user_tokens_token_hash")),
    )
    op.create_index(op.f("ix_user_tokens_user_id"), "user_tokens", ["user_id"], unique=False)

    op.create_table(
        "libraries",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("collection_type", sa.String(length=32), nullable=False),
        sa.Column("sort_order", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "collection_type IN ('movies', 'tvshows')",
            name=op.f("ck_libraries_collection_type_valid"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_libraries")),
    )

    op.create_table(
        "drive_accounts",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("provider_type", sa.String(length=32), nullable=False),
        sa.Column("base_url", sa.Text(), nullable=False),
        sa.Column("public_base_url", sa.Text(), nullable=True),
        sa.Column("encrypted_credentials", sa.Text(), nullable=False),
        sa.Column("rate_limit_qps", sa.Float(), nullable=False),
        sa.Column("is_enabled", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "provider_type IN ('mock', 'openlist', '115_open')",
            name=op.f("ck_drive_accounts_provider_type_valid"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_drive_accounts")),
    )

    op.create_table(
        "library_mounts",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("library_id", sa.String(length=32), nullable=False),
        sa.Column("drive_account_id", sa.String(length=32), nullable=False),
        sa.Column("root_external_id", sa.Text(), nullable=False),
        sa.Column("root_path", sa.Text(), nullable=False),
        sa.Column("last_scanned_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["drive_account_id"],
            ["drive_accounts.id"],
            name=op.f("fk_library_mounts_drive_account_id_drive_accounts"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["library_id"],
            ["libraries.id"],
            name=op.f("fk_library_mounts_library_id_libraries"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_library_mounts")),
    )
    op.create_index(
        op.f("ix_library_mounts_drive_account_id"),
        "library_mounts",
        ["drive_account_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_library_mounts_library_id"),
        "library_mounts",
        ["library_id"],
        unique=False,
    )

    op.create_table(
        "media_items",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("library_id", sa.String(length=32), nullable=False),
        sa.Column("item_type", sa.String(length=16), nullable=False),
        sa.Column("match_key", sa.String(length=255), nullable=False),
        sa.Column("match_source", sa.String(length=16), nullable=False),
        sa.Column("metadata_locked", sa.Boolean(), nullable=False),
        sa.Column("is_available", sa.Boolean(), nullable=False),
        sa.Column("parent_id", sa.String(length=32), nullable=True),
        sa.Column("series_id", sa.String(length=32), nullable=True),
        sa.Column("tmdb_id", sa.Integer(), nullable=True),
        sa.Column("imdb_id", sa.String(length=32), nullable=True),
        sa.Column("title", sa.String(length=512), nullable=False),
        sa.Column("original_title", sa.String(length=512), nullable=True),
        sa.Column("sort_title", sa.String(length=512), nullable=False),
        sa.Column("overview", sa.Text(), nullable=True),
        sa.Column("year", sa.Integer(), nullable=True),
        sa.Column("premiere_date", sa.DateTime(timezone=True), nullable=True),
        sa.Column("season_number", sa.Integer(), nullable=True),
        sa.Column("episode_number", sa.Integer(), nullable=True),
        sa.Column("runtime_ticks", sa.BigInteger(), nullable=True),
        sa.Column("runtime_source", sa.String(length=16), nullable=False),
        sa.Column("community_rating", sa.Float(), nullable=True),
        sa.Column("official_rating", sa.String(length=32), nullable=True),
        sa.Column("genres_json", sa.Text(), nullable=True),
        sa.Column("people_json", sa.Text(), nullable=True),
        sa.Column("poster_path", sa.Text(), nullable=True),
        sa.Column("backdrop_path", sa.Text(), nullable=True),
        sa.Column("still_path", sa.Text(), nullable=True),
        sa.Column("image_tag", sa.String(length=64), nullable=True),
        sa.Column("date_added", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "item_type IN ('Movie', 'Series', 'Season', 'Episode')",
            name=op.f("ck_media_items_item_type_valid"),
        ),
        sa.CheckConstraint(
            "match_source IN ('filename', 'nfo', 'tmdb', 'manual')",
            name=op.f("ck_media_items_match_source_valid"),
        ),
        sa.CheckConstraint(
            "runtime_source IN ('none', 'estimated', 'mock', 'tmdb', 'nfo', 'probe')",
            name=op.f("ck_media_items_runtime_source_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["library_id"],
            ["libraries.id"],
            name=op.f("fk_media_items_library_id_libraries"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["parent_id"],
            ["media_items.id"],
            name=op.f("fk_media_items_parent_id_media_items"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["series_id"],
            ["media_items.id"],
            name=op.f("fk_media_items_series_id_media_items"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_media_items")),
        sa.UniqueConstraint(
            "library_id",
            "item_type",
            "match_key",
            name="uq_media_items_library_type_match_key",
        ),
    )
    op.create_index(op.f("ix_media_items_parent_id"), "media_items", ["parent_id"], unique=False)
    op.create_index(
        "uq_media_items_tmdb",
        "media_items",
        ["library_id", "item_type", "tmdb_id"],
        unique=True,
        sqlite_where=sa.text("tmdb_id IS NOT NULL AND item_type IN ('Movie', 'Series')"),
        postgresql_where=sa.text("tmdb_id IS NOT NULL AND item_type IN ('Movie', 'Series')"),
    )
    op.create_index(
        "uq_media_items_series_season",
        "media_items",
        ["series_id", "season_number"],
        unique=True,
        sqlite_where=sa.text("item_type = 'Season' AND series_id IS NOT NULL"),
        postgresql_where=sa.text("item_type = 'Season' AND series_id IS NOT NULL"),
    )
    op.create_index(
        "uq_media_items_series_episode",
        "media_items",
        ["series_id", "season_number", "episode_number"],
        unique=True,
        sqlite_where=sa.text("item_type = 'Episode' AND series_id IS NOT NULL"),
        postgresql_where=sa.text("item_type = 'Episode' AND series_id IS NOT NULL"),
    )
    op.create_index(
        "ix_media_items_lib_type_avail_sort",
        "media_items",
        ["library_id", "item_type", "is_available", "sort_title"],
        unique=False,
    )
    op.create_index(
        "ix_media_items_lib_type_avail_added",
        "media_items",
        ["library_id", "item_type", "is_available", "date_added"],
        unique=False,
    )
    op.create_index(
        "ix_media_items_series_type_s_e",
        "media_items",
        ["series_id", "item_type", "season_number", "episode_number"],
        unique=False,
    )

    op.create_table(
        "media_files",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("media_item_id", sa.String(length=32), nullable=True),
        sa.Column("drive_account_id", sa.String(length=32), nullable=False),
        sa.Column("library_mount_id", sa.String(length=32), nullable=True),
        sa.Column("drive_type", sa.String(length=32), nullable=False),
        sa.Column("external_file_id", sa.Text(), nullable=False),
        sa.Column("external_file_id_hash", sa.String(length=64), nullable=False),
        sa.Column("pick_code", sa.String(length=128), nullable=True),
        sa.Column("file_name", sa.String(length=512), nullable=False),
        sa.Column("file_path", sa.Text(), nullable=False),
        sa.Column("parent_dir_path", sa.Text(), nullable=False),
        sa.Column("file_size", sa.BigInteger(), nullable=False),
        sa.Column("container", sa.String(length=32), nullable=True),
        sa.Column("resolution", sa.String(length=32), nullable=True),
        sa.Column("video_codec", sa.String(length=32), nullable=True),
        sa.Column("audio_codec", sa.String(length=32), nullable=True),
        sa.Column("hdr_type", sa.String(length=32), nullable=True),
        sa.Column("runtime_ticks", sa.BigInteger(), nullable=True),
        sa.Column("media_streams_json", sa.Text(), nullable=True),
        sa.Column("scrape_status", sa.String(length=32), nullable=False),
        sa.Column("remote_mtime", sa.DateTime(timezone=True), nullable=True),
        sa.Column("is_available", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["drive_account_id"],
            ["drive_accounts.id"],
            name=op.f("fk_media_files_drive_account_id_drive_accounts"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["library_mount_id"],
            ["library_mounts.id"],
            name=op.f("fk_media_files_library_mount_id_library_mounts"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["media_item_id"],
            ["media_items.id"],
            name=op.f("fk_media_files_media_item_id_media_items"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_media_files")),
        sa.UniqueConstraint(
            "drive_account_id",
            "external_file_id_hash",
            name="uq_media_files_drive_ext_hash",
        ),
    )
    op.create_index(
        op.f("ix_media_files_library_mount_id"),
        "media_files",
        ["library_mount_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_media_files_media_item_id"),
        "media_files",
        ["media_item_id"],
        unique=False,
    )

    op.create_table(
        "media_subtitles",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("media_file_id", sa.String(length=32), nullable=False),
        sa.Column("drive_account_id", sa.String(length=32), nullable=False),
        sa.Column("external_file_id", sa.Text(), nullable=False),
        sa.Column("external_file_id_hash", sa.String(length=64), nullable=False),
        sa.Column("pick_code", sa.String(length=128), nullable=True),
        sa.Column("file_name", sa.String(length=512), nullable=False),
        sa.Column("codec", sa.String(length=32), nullable=False),
        sa.Column("language", sa.String(length=32), nullable=False),
        sa.Column("display_title", sa.String(length=128), nullable=False),
        sa.Column("is_default", sa.Boolean(), nullable=False),
        sa.Column("is_forced", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["drive_account_id"],
            ["drive_accounts.id"],
            name=op.f("fk_media_subtitles_drive_account_id_drive_accounts"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["media_file_id"],
            ["media_files.id"],
            name=op.f("fk_media_subtitles_media_file_id_media_files"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_media_subtitles")),
        sa.UniqueConstraint(
            "media_file_id",
            "drive_account_id",
            "external_file_id_hash",
            name="uq_media_subtitles_file_drive_ext_hash",
        ),
    )
    op.create_index(
        op.f("ix_media_subtitles_media_file_id"),
        "media_subtitles",
        ["media_file_id"],
        unique=False,
    )

    op.create_table(
        "user_play_states",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("user_id", sa.String(length=32), nullable=False),
        sa.Column("media_item_id", sa.String(length=32), nullable=False),
        sa.Column("position_ticks", sa.BigInteger(), nullable=False),
        sa.Column("played", sa.Boolean(), nullable=False),
        sa.Column("play_count", sa.Integer(), nullable=False),
        sa.Column("is_favorite", sa.Boolean(), nullable=False),
        sa.Column("last_media_source_id", sa.String(length=32), nullable=True),
        sa.Column("last_played_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["last_media_source_id"],
            ["media_files.id"],
            name=op.f("fk_user_play_states_last_media_source_id_media_files"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["media_item_id"],
            ["media_items.id"],
            name=op.f("fk_user_play_states_media_item_id_media_items"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_user_play_states_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_user_play_states")),
        sa.UniqueConstraint("user_id", "media_item_id", name="uq_user_play_states_user_item"),
    )
    op.create_index(
        "ix_user_play_states_user_played_last",
        "user_play_states",
        ["user_id", "played", "last_played_at"],
        unique=False,
    )
    op.create_index(
        "ix_user_play_states_user_fav",
        "user_play_states",
        ["user_id", "is_favorite"],
        unique=False,
    )

    op.create_table(
        "drive_directories",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("drive_account_id", sa.String(length=32), nullable=False),
        sa.Column("library_mount_id", sa.String(length=32), nullable=False),
        sa.Column("external_dir_id", sa.Text(), nullable=False),
        sa.Column("external_dir_id_hash", sa.String(length=64), nullable=False),
        sa.Column("dir_path", sa.Text(), nullable=False),
        sa.Column("remote_mtime", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_scanned_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["drive_account_id"],
            ["drive_accounts.id"],
            name=op.f("fk_drive_directories_drive_account_id_drive_accounts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["library_mount_id"],
            ["library_mounts.id"],
            name=op.f("fk_drive_directories_library_mount_id_library_mounts"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_drive_directories")),
        sa.UniqueConstraint(
            "drive_account_id",
            "external_dir_id_hash",
            name="uq_drive_directories_drive_ext_hash",
        ),
    )
    op.create_index(
        op.f("ix_drive_directories_library_mount_id"),
        "drive_directories",
        ["library_mount_id"],
        unique=False,
    )

    op.create_table(
        "scrape_directory_cache",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("drive_account_id", sa.String(length=32), nullable=False),
        sa.Column("dir_path", sa.Text(), nullable=False),
        sa.Column("dir_path_hash", sa.String(length=64), nullable=False),
        sa.Column("scope_type", sa.String(length=32), nullable=False),
        sa.Column("media_type", sa.String(length=32), nullable=True),
        sa.Column("tmdb_id", sa.Integer(), nullable=True),
        sa.Column("season_number", sa.Integer(), nullable=True),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "scope_type IN ('single_movie', 'series', 'season', 'mixed_directory')",
            name=op.f("ck_scrape_directory_cache_scope_type_valid"),
        ),
        sa.CheckConstraint(
            "source IN ('nfo', 'rule', 'llm', 'manual')",
            name=op.f("ck_scrape_directory_cache_source_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["drive_account_id"],
            ["drive_accounts.id"],
            name=op.f("fk_scrape_directory_cache_drive_account_id_drive_accounts"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_scrape_directory_cache")),
        sa.UniqueConstraint(
            "drive_account_id",
            "dir_path_hash",
            name="uq_scrape_dir_cache_drive_path_hash",
        ),
    )

    op.create_table(
        "scan_tasks",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("library_mount_id", sa.String(length=32), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("scanned_dirs", sa.Integer(), nullable=False),
        sa.Column("added_files", sa.Integer(), nullable=False),
        sa.Column("updated_files", sa.Integer(), nullable=False),
        sa.Column("unavailable_files", sa.Integer(), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('pending', 'running', 'succeeded', 'failed')",
            name=op.f("ck_scan_tasks_status_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["library_mount_id"],
            ["library_mounts.id"],
            name=op.f("fk_scan_tasks_library_mount_id_library_mounts"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_scan_tasks")),
    )
    op.create_index(
        op.f("ix_scan_tasks_library_mount_id"),
        "scan_tasks",
        ["library_mount_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_scan_tasks_library_mount_id"), table_name="scan_tasks")
    op.drop_table("scan_tasks")
    op.drop_table("scrape_directory_cache")
    op.drop_index(op.f("ix_drive_directories_library_mount_id"), table_name="drive_directories")
    op.drop_table("drive_directories")
    op.drop_index("ix_user_play_states_user_fav", table_name="user_play_states")
    op.drop_index("ix_user_play_states_user_played_last", table_name="user_play_states")
    op.drop_table("user_play_states")
    op.drop_index(op.f("ix_media_subtitles_media_file_id"), table_name="media_subtitles")
    op.drop_table("media_subtitles")
    op.drop_index(op.f("ix_media_files_media_item_id"), table_name="media_files")
    op.drop_index(op.f("ix_media_files_library_mount_id"), table_name="media_files")
    op.drop_table("media_files")
    op.drop_index("ix_media_items_series_type_s_e", table_name="media_items")
    op.drop_index("ix_media_items_lib_type_avail_added", table_name="media_items")
    op.drop_index("ix_media_items_lib_type_avail_sort", table_name="media_items")
    op.drop_index("uq_media_items_series_episode", table_name="media_items")
    op.drop_index("uq_media_items_series_season", table_name="media_items")
    op.drop_index("uq_media_items_tmdb", table_name="media_items")
    op.drop_index(op.f("ix_media_items_parent_id"), table_name="media_items")
    op.drop_table("media_items")
    op.drop_index(op.f("ix_library_mounts_library_id"), table_name="library_mounts")
    op.drop_index(op.f("ix_library_mounts_drive_account_id"), table_name="library_mounts")
    op.drop_table("library_mounts")
    op.drop_table("drive_accounts")
    op.drop_table("libraries")
    op.drop_index(op.f("ix_user_tokens_user_id"), table_name="user_tokens")
    op.drop_table("user_tokens")
    op.drop_table("users")
    op.drop_table("system_settings")
