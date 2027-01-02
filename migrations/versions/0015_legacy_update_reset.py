from alembic import op

revision = "0015"
down_revision = "0014"


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS telegram_updates_legacy (
            workspace_id uuid NOT NULL,
            legacy_bot_id bigint,
            update_id bigint NOT NULL,
            kind text NOT NULL,
            status text NOT NULL,
            command text,
            created_at timestamptz NOT NULL,
            archived_at timestamptz NOT NULL DEFAULT clock_timestamp()
        )
    """)
    op.execute("""CREATE INDEX IF NOT EXISTS telegram_legacy_updates_workspace
                  ON telegram_updates_legacy(workspace_id, created_at DESC, update_id DESC)""")
    op.execute("""
        CREATE TABLE IF NOT EXISTS telegram_poll_state_legacy (
            workspace_id uuid NOT NULL,
            legacy_bot_id bigint,
            last_update_id bigint NOT NULL,
            last_update_at timestamptz,
            updated_at timestamptz NOT NULL,
            archived_at timestamptz NOT NULL DEFAULT clock_timestamp()
        )
    """)
    op.execute("""
        INSERT INTO telegram_updates_legacy
            (workspace_id, legacy_bot_id, update_id, kind, status, command, created_at)
        SELECT workspace_id, bot_id, update_id, kind, status, command, created_at
        FROM telegram_updates
    """)
    op.execute("DELETE FROM telegram_updates")
    op.execute("""
        INSERT INTO telegram_poll_state_legacy
            (workspace_id, legacy_bot_id, last_update_id, last_update_at, updated_at)
        SELECT workspace_id, bot_id, last_update_id, last_update_at, updated_at
        FROM telegram_poll_state
    """)
    op.execute("DELETE FROM telegram_poll_state")


def downgrade() -> None:
    pass
