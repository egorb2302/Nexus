from alembic import op

revision = "0010"
down_revision = "0009"


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute("""
        CREATE TABLE collections (
            workspace_id uuid NOT NULL,
            id uuid NOT NULL,
            name text NOT NULL,
            kind text NOT NULL CHECK (kind IN ('notes','vacancies')),
            revision integer NOT NULL DEFAULT 0,
            PRIMARY KEY (workspace_id, id)
        )
    """)
    op.execute("""
        CREATE TABLE collection_grants (
            workspace_id uuid NOT NULL,
            collection_id uuid NOT NULL,
            PRIMARY KEY (workspace_id, collection_id),
            FOREIGN KEY (workspace_id, collection_id) REFERENCES collections ON DELETE CASCADE
        )
    """)
    op.execute("""
        CREATE TABLE collection_revisions (
            workspace_id uuid NOT NULL,
            collection_id uuid NOT NULL,
            revision integer NOT NULL,
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            action text NOT NULL,
            PRIMARY KEY (workspace_id, collection_id, revision),
            FOREIGN KEY (workspace_id, collection_id) REFERENCES collections ON DELETE CASCADE
        )
    """)
    op.execute("""
        CREATE TABLE knowledge_documents (
            workspace_id uuid NOT NULL,
            collection_id uuid NOT NULL,
            revision integer NOT NULL,
            key text NOT NULL,
            title text NOT NULL,
            company text NOT NULL,
            skills jsonb NOT NULL,
            body text NOT NULL,
            PRIMARY KEY (workspace_id, collection_id, revision, key),
            UNIQUE (workspace_id, collection_id, key),
            FOREIGN KEY (workspace_id, collection_id, revision) REFERENCES collection_revisions
        )
    """)
    op.execute("""
        CREATE TABLE knowledge_chunks (
            workspace_id uuid NOT NULL,
            collection_id uuid NOT NULL,
            revision integer NOT NULL,
            key text NOT NULL,
            part integer NOT NULL,
            excerpt text NOT NULL,
            terms tsvector NOT NULL,
            embedding vector(384) NOT NULL,
            PRIMARY KEY (workspace_id, collection_id, revision, key, part),
            FOREIGN KEY (workspace_id, collection_id, revision, key)
                REFERENCES knowledge_documents ON DELETE CASCADE
        )
    """)
    op.execute("CREATE INDEX knowledge_terms ON knowledge_chunks USING gin(terms)")


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
          IF EXISTS (SELECT FROM collections) THEN
            RAISE EXCEPTION 'Cannot downgrade with knowledge collections';
          END IF;
        END $$
    """)
    for table in (
        "knowledge_chunks",
        "knowledge_documents",
        "collection_revisions",
        "collection_grants",
        "collections",
    ):
        op.execute(f"DROP TABLE {table}")
