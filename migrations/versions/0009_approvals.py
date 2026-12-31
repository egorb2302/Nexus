from alembic import op

revision = "0009"
down_revision = "0008"


def upgrade() -> None:
    op.execute("""
        CREATE TABLE simulation_grants (
            workspace_id uuid PRIMARY KEY,
            grant_id uuid NOT NULL DEFAULT gen_random_uuid()
        )
    """)
    op.execute("""INSERT INTO simulation_grants(workspace_id)
                  VALUES ('bce876df-11ed-41c4-baff-a7a34e679846')""")
    op.execute("""
        CREATE TABLE approvals (
            workspace_id uuid NOT NULL,
            id uuid NOT NULL,
            run_id uuid NOT NULL,
            node_id text NOT NULL,
            version_id uuid NOT NULL,
            grant_id uuid NOT NULL,
            revision integer NOT NULL CHECK (revision > 0),
            previous_id uuid,
            recipient text NOT NULL,
            message text NOT NULL,
            payload_hash text NOT NULL,
            status text NOT NULL DEFAULT 'pending' CHECK (status IN
                ('pending','approved','returned','rejected','superseded','expired','simulated')),
            created_at timestamptz NOT NULL DEFAULT statement_timestamp(),
            expires_at timestamptz NOT NULL DEFAULT statement_timestamp() + interval '24 hours',
            decided_at timestamptz,
            simulated_at timestamptz,
            PRIMARY KEY (workspace_id, id),
            UNIQUE (workspace_id, run_id, node_id, revision),
            UNIQUE (workspace_id, previous_id),
            FOREIGN KEY (workspace_id, previous_id) REFERENCES approvals,
            FOREIGN KEY (workspace_id, version_id) REFERENCES versions,
            FOREIGN KEY (workspace_id, run_id, node_id)
                REFERENCES local_inbox ON DELETE CASCADE
        )
    """)
    op.execute("""
        CREATE TABLE approval_events (
            workspace_id uuid NOT NULL,
            approval_id uuid NOT NULL,
            status text NOT NULL,
            recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY (workspace_id, approval_id, status)
        )
    """)
    op.execute("""
        CREATE FUNCTION approval_audit() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                INSERT INTO approval_events(workspace_id,approval_id,status)
                VALUES (OLD.workspace_id, OLD.id, 'deleted');
            ELSE
                INSERT INTO approval_events(workspace_id,approval_id,status)
                VALUES (NEW.workspace_id, NEW.id, NEW.status);
            END IF;
            RETURN NULL;
        END
        $$
    """)
    op.execute("""CREATE TRIGGER approval_audit AFTER INSERT OR UPDATE OF status OR DELETE
                  ON approvals FOR EACH ROW EXECUTE FUNCTION approval_audit()""")


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (
                SELECT FROM runs r JOIN commands c ON c.workspace_id=r.workspace_id
                  AND c.response->>'run_id'=r.run_id::text
                WHERE c.operation LIKE 'sample-inbox:%'
                  AND r.status IN ('queued','running','retry_wait')
            ) THEN
                RAISE EXCEPTION 'Finish or cancel sample Inbox runs before downgrade';
            END IF;
            IF EXISTS (SELECT FROM approval_events) OR EXISTS (SELECT FROM approvals)
               OR NOT EXISTS (SELECT FROM simulation_grants
                   WHERE workspace_id='bce876df-11ed-41c4-baff-a7a34e679846')
               OR (SELECT count(*) FROM simulation_grants) <> 1 THEN
                RAISE EXCEPTION 'Cannot remove approval history or changed permissions';
            END IF;
        END $$
    """)
    op.drop_table("approvals")
    op.execute("DROP FUNCTION approval_audit()")
    op.drop_table("approval_events")
    op.drop_table("simulation_grants")
