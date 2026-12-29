from alembic import op

revision = "0001"
down_revision = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE workflows (
            workspace_id uuid NOT NULL,
            id uuid NOT NULL,
            name text NOT NULL,
            revision bigint NOT NULL DEFAULT 1 CHECK (revision > 0),
            graph jsonb NOT NULL,
            layout jsonb NOT NULL,
            updated_at timestamptz NOT NULL DEFAULT statement_timestamp(),
            PRIMARY KEY (workspace_id, id)
        )
    """)
    op.execute("""
        CREATE TABLE commands (
            workspace_id uuid NOT NULL,
            operation text NOT NULL,
            command_key text NOT NULL,
            fingerprint text NOT NULL,
            response jsonb NOT NULL,
            created_at timestamptz NOT NULL DEFAULT statement_timestamp(),
            PRIMARY KEY (workspace_id, operation, command_key)
        )
    """)


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM workflows) THEN
                RAISE EXCEPTION 'Cannot downgrade with saved drafts';
            END IF;
        END $$
    """)
    op.drop_table("commands")
    op.drop_table("workflows")
