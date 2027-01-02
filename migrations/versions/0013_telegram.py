from alembic import op

revision = "0013"
down_revision = "0012"


def upgrade() -> None:
    op.execute("""
        ALTER TABLE approvals
            ADD COLUMN provider text,
            ADD COLUMN destination text,
            ADD COLUMN connection_generation integer,
            ADD CONSTRAINT approvals_channel_check CHECK (
                (provider IS NULL AND destination IS NULL AND connection_generation IS NULL)
                OR (provider = 'telegram' AND destination IS NOT NULL
                    AND connection_generation IS NOT NULL AND connection_generation > 0)
            )
    """)
    op.execute("""
        CREATE TABLE integration_connections (
            workspace_id uuid NOT NULL,
            provider text NOT NULL CHECK (provider = 'telegram'),
            connection_id uuid NOT NULL UNIQUE DEFAULT gen_random_uuid(),
            status text NOT NULL DEFAULT 'disabled'
                CHECK (status IN ('disabled','enabled','revoked')),
            generation integer NOT NULL DEFAULT 1 CHECK (generation > 0),
            bot_id bigint,
            bot_username text,
            destination_chat_id text,
            destination_label text,
            verified_at timestamptz,
            webhook_present boolean NOT NULL DEFAULT false,
            webhook_checked_at timestamptz,
            enabled_at timestamptz,
            disabled_at timestamptz,
            revoked_at timestamptz,
            last_error_code text,
            last_error_at timestamptz,
            updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY (workspace_id, provider),
            CHECK (status <> 'enabled' OR (
                verified_at IS NOT NULL AND destination_chat_id IS NOT NULL
                AND bot_id IS NOT NULL
            ))
        )
    """)
    op.execute("""
        CREATE TABLE external_deliveries (
            workspace_id uuid NOT NULL,
            delivery_id uuid NOT NULL,
            approval_id uuid NOT NULL,
            run_id uuid NOT NULL,
            node_id text NOT NULL,
            version_id uuid NOT NULL,
            approval_revision integer NOT NULL CHECK (approval_revision > 0),
            provider text NOT NULL CHECK (provider = 'telegram'),
            destination_chat_id text NOT NULL,
            connection_generation integer NOT NULL CHECK (connection_generation > 0),
            payload_hash text NOT NULL,
            content_hash text NOT NULL,
            status text NOT NULL DEFAULT 'ready' CHECK (status IN
                ('ready','sending','delivered','retryable','permanent','unknown','cancelled')),
            error_code text,
            http_status integer,
            retry_after integer CHECK (retry_after IS NULL OR retry_after >= 0),
            attempts integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
            next_attempt_at timestamptz,
            attempt_token uuid,
            attempt_started_at timestamptz,
            lease_until timestamptz,
            created_at timestamptz NOT NULL DEFAULT statement_timestamp(),
            updated_at timestamptz NOT NULL DEFAULT statement_timestamp(),
            completed_at timestamptz,
            reconciled_at timestamptz,
            PRIMARY KEY (workspace_id, delivery_id),
            UNIQUE (workspace_id, approval_id, provider),
            FOREIGN KEY (workspace_id, run_id) REFERENCES runs,
            FOREIGN KEY (workspace_id, version_id) REFERENCES versions,
            FOREIGN KEY (workspace_id, run_id, node_id)
                REFERENCES local_inbox ON DELETE CASCADE
        )
    """)
    op.execute("""CREATE INDEX external_delivery_history ON external_deliveries
                  (workspace_id, created_at DESC, delivery_id DESC)""")
    op.execute("""CREATE INDEX external_delivery_inbox ON external_deliveries
                  (workspace_id, run_id, node_id, created_at DESC)""")
    op.execute("""
        CREATE TABLE external_delivery_parts (
            workspace_id uuid NOT NULL,
            delivery_id uuid NOT NULL,
            part_index integer NOT NULL CHECK (part_index > 0),
            text text NOT NULL,
            status text NOT NULL DEFAULT 'pending' CHECK (status IN
                ('pending','sending','delivered','unknown','permanent','cancelled')),
            error_code text,
            http_status integer,
            provider_message_id bigint,
            attempts integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
            sent_at timestamptz,
            updated_at timestamptz NOT NULL DEFAULT statement_timestamp(),
            PRIMARY KEY (workspace_id, delivery_id, part_index),
            FOREIGN KEY (workspace_id, delivery_id)
                REFERENCES external_deliveries ON DELETE CASCADE
        )
    """)
    op.execute("""
        CREATE TABLE external_delivery_events (
            workspace_id uuid NOT NULL,
            delivery_id uuid NOT NULL,
            sequence integer NOT NULL CHECK (sequence > 0),
            status text NOT NULL,
            part_index integer,
            error_code text,
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY (workspace_id, delivery_id, sequence),
            FOREIGN KEY (workspace_id, delivery_id)
                REFERENCES external_deliveries ON DELETE CASCADE
        )
    """)
    op.execute("""
        CREATE TABLE telegram_updates (
            workspace_id uuid NOT NULL,
            update_id bigint NOT NULL,
            kind text NOT NULL,
            status text NOT NULL CHECK (status IN
                ('accepted','ignored','unauthorized','unsupported','rejected')),
            command text,
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY (workspace_id, update_id)
        )
    """)
    op.execute("""
        CREATE TABLE telegram_poll_state (
            workspace_id uuid PRIMARY KEY,
            last_update_id bigint NOT NULL DEFAULT 0,
            updated_at timestamptz NOT NULL DEFAULT clock_timestamp()
        )
    """)


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM external_deliveries)
               OR EXISTS (SELECT FROM telegram_updates)
               OR EXISTS (SELECT FROM integration_connections)
               OR EXISTS (SELECT FROM approvals WHERE provider IS NOT NULL) THEN
                RAISE EXCEPTION 'Cannot remove Telegram delivery history';
            END IF;
        END $$
    """)
    op.drop_table("telegram_poll_state")
    op.drop_table("telegram_updates")
    op.drop_table("external_delivery_events")
    op.drop_table("external_delivery_parts")
    op.drop_table("external_deliveries")
    op.drop_table("integration_connections")
    op.execute("ALTER TABLE approvals DROP CONSTRAINT approvals_channel_check")
    op.execute("""
        ALTER TABLE approvals
            DROP COLUMN connection_generation,
            DROP COLUMN destination,
            DROP COLUMN provider
    """)
