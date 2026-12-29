from alembic import op

revision = "0003"
down_revision = "0002"


def upgrade() -> None:
    op.execute("""
        CREATE TABLE step_runs (
            workspace_id uuid NOT NULL,
            run_id uuid NOT NULL,
            node_id text NOT NULL,
            ordinal integer NOT NULL CHECK (ordinal > 0),
            status text NOT NULL CHECK (
                status IN ('succeeded','skipped','blocked','failed','partial')
            ),
            input_digest text NOT NULL,
            port text,
            output jsonb,
            warnings jsonb NOT NULL,
            error_code text,
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY (workspace_id, run_id, node_id),
            UNIQUE (workspace_id, run_id, ordinal),
            FOREIGN KEY (workspace_id, run_id) REFERENCES runs
        )
    """)
    op.execute("""
        CREATE TABLE run_events (
            workspace_id uuid NOT NULL,
            run_id uuid NOT NULL,
            sequence integer NOT NULL CHECK (sequence > 0),
            kind text NOT NULL CHECK (kind IN ('run','step')),
            status text NOT NULL,
            node_id text,
            warnings jsonb NOT NULL DEFAULT '[]',
            error_code text,
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY (workspace_id, run_id, sequence),
            FOREIGN KEY (workspace_id, run_id) REFERENCES runs,
            FOREIGN KEY (workspace_id, run_id, node_id) REFERENCES step_runs
        )
    """)
    op.execute("""
        INSERT INTO run_events(workspace_id, run_id, sequence, kind, status, created_at)
        SELECT workspace_id, run_id, 1, 'run', status, created_at
        FROM runs JOIN run_inputs USING (workspace_id, run_id)
    """)


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (
                SELECT FROM run_inputs r, jsonb_array_elements(r.input_refs) ref
                WHERE ref ? 'unavailable'
            ) THEN
                RAISE EXCEPTION 'Incompatible demo inputs for N03';
            END IF;
            IF EXISTS (SELECT FROM runs WHERE status <> 'queued') THEN
                RAISE EXCEPTION 'Cannot remove execution history';
            END IF;
            IF EXISTS (
                SELECT FROM (SELECT graph FROM workflows UNION ALL SELECT graph FROM versions) g,
                            jsonb_array_elements(g.graph->'nodes') n
                WHERE n->>'type' IN ('join', 'condition')
                   OR (n->>'type' = 'merge' AND n->>'version' = '2')
            ) THEN
                RAISE EXCEPTION 'Incompatible workflow contracts for N03';
            END IF;
        END $$
    """)
    op.drop_table("run_events")
    op.drop_table("step_runs")
