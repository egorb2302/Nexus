from alembic import op

revision = "0004"
down_revision = "0003"


def upgrade() -> None:
    op.execute("""ALTER TABLE runs ADD COLUMN dispatch text NOT NULL DEFAULT 'manual'
                  CHECK (dispatch IN ('manual','background'))""")
    op.execute("""
        CREATE TABLE outbox (
            workspace_id uuid NOT NULL,
            run_id uuid NOT NULL,
            ordinal integer NOT NULL CHECK (ordinal > 0),
            id uuid UNIQUE NOT NULL,
            timeout_seconds integer NOT NULL CHECK (timeout_seconds IN (10,60)),
            available_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            next_send_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            deliveries integer NOT NULL DEFAULT 0,
            closed_at timestamptz,
            PRIMARY KEY (workspace_id, run_id, ordinal),
            FOREIGN KEY (workspace_id, run_id) REFERENCES runs
        )
    """)
    op.execute("""CREATE UNIQUE INDEX one_open_step ON outbox(workspace_id, run_id)
                  WHERE closed_at IS NULL""")
    op.execute("""CREATE INDEX due_delivery ON outbox(workspace_id, next_send_at)
                  WHERE closed_at IS NULL""")
    op.execute("""
        CREATE TABLE attempts (
            workspace_id uuid NOT NULL,
            run_id uuid NOT NULL,
            ordinal integer NOT NULL,
            number integer NOT NULL CHECK (number BETWEEN 1 AND 3),
            token uuid UNIQUE NOT NULL,
            node_id text NOT NULL,
            input_digest text NOT NULL,
            status text NOT NULL DEFAULT 'active' CHECK (
                status IN ('active','completed','expired','cancelled','failed')
            ),
            started_at timestamptz NOT NULL DEFAULT statement_timestamp(),
            heartbeat_at timestamptz NOT NULL DEFAULT statement_timestamp(),
            lease_until timestamptz NOT NULL,
            deadline_at timestamptz NOT NULL,
            error_code text,
            finished_at timestamptz,
            PRIMARY KEY (workspace_id, run_id, ordinal, number),
            FOREIGN KEY (workspace_id, run_id, ordinal) REFERENCES outbox,
            CHECK ((status = 'active') = (finished_at IS NULL)),
            CHECK (lease_until <= deadline_at)
        )
    """)
    op.execute("""CREATE UNIQUE INDEX one_active_attempt ON attempts(workspace_id, run_id)
                  WHERE status='active'""")
    op.execute("""
        CREATE TABLE demo_inbox (
            workspace_id uuid NOT NULL,
            run_id uuid NOT NULL,
            node_id text NOT NULL,
            item_id text NOT NULL,
            brief jsonb NOT NULL,
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY (workspace_id, run_id, node_id),
            UNIQUE (workspace_id, item_id),
            FOREIGN KEY (workspace_id, run_id, node_id) REFERENCES step_runs
        )
    """)


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM runs WHERE dispatch='background') THEN
                RAISE EXCEPTION 'Cannot remove background run history';
            END IF;
        END $$
    """)
    op.drop_table("demo_inbox")
    op.drop_table("attempts")
    op.drop_table("outbox")
    op.drop_column("runs", "dispatch")
