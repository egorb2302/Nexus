from alembic import op

revision = "0002"
down_revision = "0001"


def upgrade() -> None:
    op.execute("""
        CREATE TABLE versions (
            workspace_id uuid NOT NULL,
            id uuid NOT NULL,
            workflow_id uuid NOT NULL,
            number bigint NOT NULL CHECK (number > 0),
            draft_revision bigint NOT NULL CHECK (draft_revision > 0),
            graph jsonb NOT NULL,
            layout jsonb NOT NULL,
            contracts jsonb NOT NULL,
            digest text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT statement_timestamp(),
            PRIMARY KEY (workspace_id, id),
            UNIQUE (workspace_id, workflow_id, number),
            FOREIGN KEY (workspace_id, workflow_id) REFERENCES workflows
        )
    """)
    op.execute("""
        CREATE TABLE run_inputs (
            workspace_id uuid NOT NULL,
            run_id uuid NOT NULL,
            workflow_version_id uuid NOT NULL,
            mode text NOT NULL CHECK (mode = 'dry_run'),
            input_refs jsonb NOT NULL,
            snapshot jsonb NOT NULL,
            digest text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT statement_timestamp(),
            PRIMARY KEY (workspace_id, run_id),
            FOREIGN KEY (workspace_id, workflow_version_id) REFERENCES versions
        )
    """)
    op.execute("""
        CREATE TABLE runs (
            workspace_id uuid NOT NULL,
            run_id uuid NOT NULL,
            status text NOT NULL DEFAULT 'queued',
            PRIMARY KEY (workspace_id, run_id),
            FOREIGN KEY (workspace_id, run_id) REFERENCES run_inputs
        )
    """)
    op.execute("""
        CREATE FUNCTION immutable_snapshot() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'Immutable snapshot' USING ERRCODE = '23514';
        END
        $$
    """)
    for table in ("versions", "run_inputs"):
        op.execute(
            f"CREATE TRIGGER protect_snapshot BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION immutable_snapshot()"
        )


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM versions) THEN
                RAISE EXCEPTION 'Cannot downgrade with published versions';
            END IF;
        END $$
    """)
    op.drop_table("runs")
    op.drop_table("run_inputs")
    op.drop_table("versions")
    op.execute("DROP FUNCTION immutable_snapshot()")
