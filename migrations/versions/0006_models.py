from alembic import op

revision = "0006"
down_revision = "0005"


def upgrade() -> None:
    op.execute("ALTER TABLE step_runs ADD COLUMN narrative text")
    op.execute("""
        CREATE TABLE model_calls (
            workspace_id uuid NOT NULL,
            run_id uuid NOT NULL,
            call_id uuid NOT NULL UNIQUE,
            sequence integer NOT NULL CHECK (sequence BETWEEN 1 AND 5),
            node_id text NOT NULL,
            input_digest text NOT NULL,
            purpose text NOT NULL CHECK (purpose IN ('initial','repair','retry')),
            provider text NOT NULL,
            model_id text NOT NULL,
            prompt_revision text NOT NULL,
            schema_revision text NOT NULL,
            simulated boolean NOT NULL,
            cost_estimate_micros bigint CHECK (cost_estimate_micros >= 0),
            outcome text NOT NULL DEFAULT 'unconfirmed',
            latency_ms integer,
            input_tokens integer,
            output_tokens integer,
            started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY (workspace_id, run_id, sequence),
            FOREIGN KEY (workspace_id, run_id) REFERENCES runs
        )
    """)
    op.execute("""CREATE UNIQUE INDEX one_repair ON model_calls(workspace_id, run_id, node_id)
                  WHERE purpose='repair'""")


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM run_inputs WHERE snapshot ? 'model') THEN
                RAISE EXCEPTION 'Cannot remove model policy and usage history';
            END IF;
        END $$
    """)
    op.drop_table("model_calls")
    op.drop_column("step_runs", "narrative")
