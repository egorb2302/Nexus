from alembic import op

revision = "0008"
down_revision = "0007"


def upgrade() -> None:
    op.execute("""
        CREATE TABLE schedules (
            workspace_id uuid NOT NULL,
            id uuid NOT NULL,
            workflow_id uuid NOT NULL,
            version_id uuid NOT NULL,
            trigger_id text NOT NULL,
            revision bigint NOT NULL DEFAULT 1,
            enabled boolean NOT NULL,
            catch_up boolean NOT NULL,
            timezone text NOT NULL,
            local_time text NOT NULL,
            weekdays smallint[] NOT NULL,
            next_day date NOT NULL,
            next_at timestamptz NOT NULL,
            PRIMARY KEY (workspace_id, id),
            UNIQUE (workspace_id, workflow_id, trigger_id),
            FOREIGN KEY (workspace_id, workflow_id) REFERENCES workflows,
            FOREIGN KEY (workspace_id, version_id) REFERENCES versions
        )
    """)
    op.execute("""CREATE INDEX schedule_due ON schedules(workspace_id, next_at, id)
                  WHERE enabled""")
    op.execute("""
        CREATE TABLE occurrences (
            workspace_id uuid NOT NULL,
            workflow_id uuid NOT NULL,
            trigger_id text NOT NULL,
            occurrence_key text NOT NULL,
            schedule_id uuid NOT NULL,
            version_id uuid NOT NULL,
            scheduled_at timestamptz NOT NULL,
            recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            reason text NOT NULL,
            run_id uuid,
            PRIMARY KEY (workspace_id,workflow_id,trigger_id,occurrence_key),
            FOREIGN KEY (workspace_id, schedule_id) REFERENCES schedules,
            FOREIGN KEY (workspace_id, version_id) REFERENCES versions,
            FOREIGN KEY (workspace_id, run_id) REFERENCES runs,
            UNIQUE (workspace_id, run_id)
        )
    """)
    op.execute("""CREATE INDEX schedule_history ON occurrences
                  (workspace_id,schedule_id,scheduled_at DESC,occurrence_key DESC)""")


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM schedules) OR EXISTS (
                SELECT FROM run_inputs WHERE snapshot ? 'trigger'
            ) THEN
                RAISE EXCEPTION 'Cannot remove schedules or trigger snapshots';
            END IF;
        END $$
    """)
    op.drop_table("occurrences")
    op.drop_table("schedules")
