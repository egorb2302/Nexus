from alembic import op

revision = "0012"
down_revision = "0011"


def upgrade() -> None:
    op.execute("""ALTER TABLE agent_checkpoints ADD COLUMN recover_after timestamptz""")
    op.execute("""
        UPDATE agent_checkpoints a SET recover_after=clock_timestamp()
        WHERE status='running' AND EXISTS (
            SELECT FROM commands c WHERE c.workspace_id=a.workspace_id
            AND c.operation='agent-queue:' || a.agent_id::text)
    """)
    op.execute("""CREATE INDEX agent_ready ON agent_checkpoints(workspace_id,recover_after,agent_id)
        WHERE status='running' AND recover_after IS NOT NULL""")


def downgrade() -> None:
    op.execute("ALTER TABLE agent_checkpoints DROP COLUMN recover_after")
