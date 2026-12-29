from alembic import op

revision = "0005"
down_revision = "0004"


def upgrade() -> None:
    op.execute("""
        CREATE TABLE sources (
            workspace_id uuid NOT NULL,
            id uuid NOT NULL,
            kind text NOT NULL CHECK (kind IN ('notes','calendar')),
            files jsonb NOT NULL,
            binding text NOT NULL,
            revision integer NOT NULL DEFAULT 0,
            checked_at timestamptz,
            last_success_at timestamptz,
            error_code text,
            revoked_at timestamptz,
            PRIMARY KEY (workspace_id, id)
        )
    """)
    op.execute("""
        CREATE TABLE source_revisions (
            workspace_id uuid NOT NULL,
            source_id uuid NOT NULL,
            revision integer NOT NULL CHECK (revision > 0),
            digest text NOT NULL,
            items jsonb NOT NULL,
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY (workspace_id, source_id, revision),
            FOREIGN KEY (workspace_id, source_id) REFERENCES sources
        )
    """)
    op.execute("""
        CREATE TABLE run_sources (
            workspace_id uuid NOT NULL,
            run_id uuid NOT NULL,
            source_id uuid NOT NULL,
            PRIMARY KEY (workspace_id, run_id, source_id),
            FOREIGN KEY (workspace_id, run_id) REFERENCES runs,
            FOREIGN KEY (workspace_id, source_id) REFERENCES sources
        )
    """)
    op.execute("CREATE INDEX source_usage ON run_sources(workspace_id, source_id)")


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM sources) OR EXISTS (
                SELECT FROM (SELECT graph FROM workflows UNION ALL SELECT graph FROM versions) g,
                            jsonb_array_elements(g.graph->'nodes') n
                WHERE n->>'type' IN ('read_notes', 'read_calendar') AND n->>'version'='2'
            ) THEN
                RAISE EXCEPTION 'Cannot remove source history';
            END IF;
        END $$
    """)
    op.drop_table("run_sources")
    op.drop_table("source_revisions")
    op.drop_table("sources")
