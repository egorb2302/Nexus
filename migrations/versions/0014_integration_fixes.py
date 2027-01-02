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
    op.execute("ALTER TABLE telegram_updates ADD COLUMN bot_id bigint")
    op.execute("""
        UPDATE telegram_updates u SET bot_id = COALESCE((
            SELECT c.bot_id FROM integration_connections c
            WHERE c.workspace_id=u.workspace_id AND c.provider='telegram'
              AND c.bot_id IS NOT NULL
        ), 0)
    """)
    op.execute("ALTER TABLE telegram_updates ALTER COLUMN bot_id SET NOT NULL")
    op.execute("ALTER TABLE telegram_updates DROP CONSTRAINT telegram_updates_pkey")
    op.execute("ALTER TABLE telegram_updates ADD PRIMARY KEY (workspace_id, bot_id, update_id)")
    op.execute("ALTER TABLE telegram_poll_state ADD COLUMN bot_id bigint")
    op.execute("ALTER TABLE telegram_poll_state ADD COLUMN last_update_at timestamptz")
    op.execute("""
        UPDATE telegram_poll_state p
        SET bot_id = COALESCE((
                SELECT c.bot_id FROM integration_connections c
                WHERE c.workspace_id=p.workspace_id AND c.provider='telegram'
                  AND c.bot_id IS NOT NULL
            ), 0),
            last_update_at = p.updated_at
    """)
    op.execute("ALTER TABLE telegram_poll_state ALTER COLUMN bot_id SET NOT NULL")
    op.execute("ALTER TABLE telegram_poll_state ALTER COLUMN last_update_at SET NOT NULL")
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
    op.execute("ALTER TABLE approvals DROP CONSTRAINT approvals_channel_check")
    op.execute("""
        ALTER TABLE approvals ADD CONSTRAINT approvals_channel_check CHECK (
            (provider IS NULL AND destination IS NULL AND connection_generation IS NULL)
            OR (provider = 'telegram' AND destination IS NOT NULL
                AND connection_generation IS NOT NULL AND connection_generation > 0)
        )
    """)
