from alembic import op

revision = "0014"
down_revision = "0013"


def upgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (
                SELECT FROM approvals WHERE NOT (
                    (provider IS NULL AND destination IS NULL AND connection_generation IS NULL)
                    OR (provider IS NOT NULL AND provider = 'telegram'
                        AND destination IS NOT NULL AND connection_generation IS NOT NULL
                        AND connection_generation > 0)
                )
            ) THEN
                RAISE EXCEPTION 'Invalid Telegram approval channel binding before upgrade';
            END IF;
        END $$
    """)
    op.execute("ALTER TABLE approvals DROP CONSTRAINT approvals_channel_check")
    op.execute("""
        ALTER TABLE approvals ADD CONSTRAINT approvals_channel_check CHECK (
            (provider IS NULL AND destination IS NULL AND connection_generation IS NULL)
            OR (provider IS NOT NULL AND provider = 'telegram'
                AND destination IS NOT NULL AND connection_generation IS NOT NULL
                AND connection_generation > 0)
        )
    """)
    op.execute("""
        CREATE TABLE telegram_updates_legacy (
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
    op.execute("""CREATE INDEX telegram_legacy_updates_workspace
                  ON telegram_updates_legacy(workspace_id, created_at DESC, update_id DESC)""")
    op.execute("""
        CREATE TABLE telegram_poll_state_legacy (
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
        SELECT workspace_id, NULL, update_id, kind, status, command, created_at
        FROM telegram_updates
    """)
    op.execute("DELETE FROM telegram_updates")
    op.execute("""
        INSERT INTO telegram_poll_state_legacy
            (workspace_id, legacy_bot_id, last_update_id, last_update_at, updated_at)
        SELECT workspace_id, NULL, last_update_id, updated_at, updated_at
        FROM telegram_poll_state
    """)
    op.execute("DELETE FROM telegram_poll_state")
    op.execute("ALTER TABLE telegram_updates ADD COLUMN bot_id bigint NOT NULL")
    op.execute("ALTER TABLE telegram_updates DROP CONSTRAINT telegram_updates_pkey")
    op.execute("ALTER TABLE telegram_updates ADD PRIMARY KEY (workspace_id, bot_id, update_id)")
    op.execute("ALTER TABLE telegram_poll_state ADD COLUMN bot_id bigint NOT NULL")
    op.execute("ALTER TABLE telegram_poll_state ADD COLUMN last_update_at timestamptz NOT NULL")
    op.execute("ALTER TABLE telegram_poll_state DROP CONSTRAINT telegram_poll_state_pkey")
    op.execute("ALTER TABLE telegram_poll_state ADD PRIMARY KEY (workspace_id, bot_id)")
    op.execute("ALTER TABLE external_delivery_parts ADD COLUMN uncertainty_id uuid")
    op.execute("""
        UPDATE external_delivery_parts SET uncertainty_id = gen_random_uuid()
        WHERE status = 'unknown'
    """)
    op.execute("""
        ALTER TABLE external_delivery_parts
            ADD CONSTRAINT external_delivery_parts_uncertainty_check
            CHECK ((status = 'unknown') = (uncertainty_id IS NOT NULL))
    """)


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM telegram_updates)
               OR EXISTS (SELECT FROM telegram_poll_state)
               OR EXISTS (SELECT FROM telegram_updates_legacy)
               OR EXISTS (SELECT FROM telegram_poll_state_legacy)
               OR EXISTS (SELECT FROM external_delivery_parts
                          WHERE uncertainty_id IS NOT NULL) THEN
                RAISE EXCEPTION 'Cannot downgrade Telegram bot-partitioned state';
            END IF;
        END $$
    """)
    op.execute(
        "ALTER TABLE external_delivery_parts "
        "DROP CONSTRAINT external_delivery_parts_uncertainty_check"
    )
    op.execute("ALTER TABLE external_delivery_parts DROP COLUMN uncertainty_id")
    op.execute("ALTER TABLE telegram_poll_state DROP CONSTRAINT telegram_poll_state_pkey")
    op.execute("ALTER TABLE telegram_poll_state ADD PRIMARY KEY (workspace_id)")
    op.execute("ALTER TABLE telegram_poll_state DROP COLUMN last_update_at")
    op.execute("ALTER TABLE telegram_poll_state DROP COLUMN bot_id")
    op.execute("ALTER TABLE telegram_updates DROP CONSTRAINT telegram_updates_pkey")
    op.execute("ALTER TABLE telegram_updates ADD PRIMARY KEY (workspace_id, update_id)")
    op.execute("ALTER TABLE telegram_updates DROP COLUMN bot_id")
    op.execute("DROP TABLE telegram_poll_state_legacy")
    op.execute("DROP TABLE telegram_updates_legacy")
    op.execute("ALTER TABLE approvals DROP CONSTRAINT approvals_channel_check")
    op.execute("""
        ALTER TABLE approvals ADD CONSTRAINT approvals_channel_check CHECK (
            (provider IS NULL AND destination IS NULL AND connection_generation IS NULL)
            OR (provider = 'telegram' AND destination IS NOT NULL
                AND connection_generation IS NOT NULL AND connection_generation > 0)
        )
    """)
