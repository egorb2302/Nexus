from alembic import op

revision = "0007"
down_revision = "0006"


def upgrade() -> None:
    op.execute("""ALTER TABLE run_inputs DROP CONSTRAINT run_inputs_mode_check,
                  ADD CHECK (mode IN ('dry_run','local'))""")
    op.execute("""
        CREATE TABLE local_inbox (
            workspace_id uuid NOT NULL,
            run_id uuid NOT NULL,
            node_id text NOT NULL,
            item_id text NOT NULL,
            brief jsonb NOT NULL,
            context jsonb NOT NULL,
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY (workspace_id, run_id, node_id),
            FOREIGN KEY (workspace_id, run_id) REFERENCES runs
        )
    """)
    op.execute("""CREATE INDEX inbox_recent ON local_inbox
                  (workspace_id, created_at DESC, run_id DESC, node_id DESC)""")


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM run_inputs WHERE mode='local')
               OR EXISTS (SELECT FROM (SELECT graph FROM workflows
                                       UNION ALL SELECT graph FROM versions) g,
                  jsonb_array_elements(graph->'nodes') n
                  WHERE (n->>'type',n->>'version') IN
                     (('read_notes','3'),('extract_tasks','2'),('compose_brief','2')))
               OR EXISTS (SELECT FROM source_revisions r, jsonb_array_elements(r.items) i
                          WHERE i ? 'due_at') THEN
                RAISE EXCEPTION 'Cannot remove daily brief support';
            END IF;
        END $$
    """)
    op.drop_table("local_inbox")
    op.execute("""ALTER TABLE run_inputs DROP CONSTRAINT run_inputs_mode_check,
                  ADD CHECK (mode = 'dry_run')""")
