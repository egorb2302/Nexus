from alembic import op

revision = "0011"
down_revision = "0010"


def upgrade() -> None:
    op.execute("""
        CREATE TABLE agent_checkpoints (
            workspace_id uuid NOT NULL,
            agent_id uuid NOT NULL,
            run_id uuid NOT NULL,
            node_id text NOT NULL,
            collection_id uuid NOT NULL,
            revision integer NOT NULL,
            query text NOT NULL,
            required_hits integer NOT NULL CHECK (required_hits BETWEEN 1 AND 5),
            max_tools integer NOT NULL CHECK (max_tools BETWEEN 1 AND 10),
            approval_id uuid,
            payload_hash text,
            status text NOT NULL DEFAULT 'running',
            next_tool text NOT NULL DEFAULT 'lexical',
            tools_used integer NOT NULL DEFAULT 0 CHECK (tools_used BETWEEN 0 AND max_tools),
            pending jsonb NOT NULL DEFAULT '[]',
            citations jsonb NOT NULL DEFAULT '[]',
            PRIMARY KEY (workspace_id, agent_id),
            FOREIGN KEY (workspace_id, run_id, node_id) REFERENCES local_inbox ON DELETE CASCADE,
            FOREIGN KEY (workspace_id, collection_id)
                REFERENCES collection_grants ON DELETE CASCADE,
            CHECK ((approval_id IS NULL) = (payload_hash IS NULL))
        )
    """)
    op.execute("""
        CREATE TABLE agent_events (
            workspace_id uuid NOT NULL,
            run_id uuid NOT NULL,
            agent_id uuid NOT NULL,
            sequence integer NOT NULL,
            tool text NOT NULL CHECK (tool IN ('lexical','hybrid','citation','simulate')),
            outcome text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY (workspace_id, agent_id, sequence),
            FOREIGN KEY (workspace_id, run_id) REFERENCES runs
        )
    """)
    op.execute("CREATE INDEX agent_usage ON agent_events(workspace_id,run_id)")
    op.execute("""
        CREATE FUNCTION invalidate_agent_evidence() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            UPDATE agent_checkpoints SET query='',pending='[]',citations='[]',payload_hash=NULL,
                approval_id=NULL,status='collection_changed',next_tool=''
            WHERE workspace_id=NEW.workspace_id AND collection_id=NEW.id
              AND revision=OLD.revision;
            RETURN NEW;
        END $$
    """)
    op.execute("""
        CREATE TRIGGER agent_revision AFTER UPDATE OF revision ON collections
        FOR EACH ROW EXECUTE FUNCTION invalidate_agent_evidence()
    """)


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
          IF EXISTS (SELECT FROM agent_checkpoints) OR EXISTS (SELECT FROM agent_events) THEN
            RAISE EXCEPTION 'Cannot downgrade with agent history';
          END IF;
        END $$
    """)
    op.execute("DROP TRIGGER agent_revision ON collections")
    op.execute("DROP FUNCTION invalidate_agent_evidence()")
    op.execute("DROP TABLE agent_events, agent_checkpoints")
