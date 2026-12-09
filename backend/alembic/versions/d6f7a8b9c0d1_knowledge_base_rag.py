"""Knowledge base & RAG: pgvector, knowledge bases, documents, chunks

Revision ID: d6f7a8b9c0d1
Revises: c5e6f7a8b9c0
Create Date: 2026-12-09 12:00:00.000000
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from app.core.config import get_settings

revision = "d6f7a8b9c0d1"
down_revision = "c5e6f7a8b9c0"
branch_labels = None
depends_on = None

UUID = postgresql.UUID(as_uuid=True)
JSONB = postgresql.JSONB(astext_type=sa.Text())
TABLES = ["knowledge_bases", "kb_documents", "kb_document_blobs", "kb_chunks"]


def _tenant():
    return sa.Column("tenant_id", UUID, sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)


def _ts(name, nullable=False, default=True):
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable,
                     server_default=sa.func.now() if default else None)


def upgrade() -> None:
    dims = get_settings().embedding_dimensions
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    op.create_table(
        "knowledge_bases",
        sa.Column("id", UUID, primary_key=True),
        _tenant(),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("retrieval_settings", JSONB, nullable=False, server_default="{}"),
        sa.Column("created_by", UUID, sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        _ts("created_at"),
        _ts("updated_at"),
        sa.UniqueConstraint("tenant_id", "name", name="uq_knowledge_base_name"),
    )
    op.create_index("ix_knowledge_bases_tenant", "knowledge_bases", ["tenant_id"])

    op.create_table(
        "kb_documents",
        sa.Column("id", UUID, primary_key=True),
        _tenant(),
        sa.Column("knowledge_base_id", UUID, sa.ForeignKey("knowledge_bases.id", ondelete="CASCADE"), nullable=False),
        sa.Column("filename", sa.String(255), nullable=False),
        sa.Column("extension", sa.String(16), nullable=False),
        sa.Column("mime_type", sa.String(128), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("error_code", sa.String(48), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("page_count", sa.Integer(), nullable=True),
        sa.Column("chunk_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("char_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("embedding_model", sa.String(128), nullable=True),
        _ts("processing_started_at", True, False),
        _ts("processed_at", True, False),
        sa.Column("created_by", UUID, sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        _ts("created_at"),
        _ts("updated_at"),
        sa.UniqueConstraint("knowledge_base_id", "content_hash", name="uq_kb_document_hash"),
    )
    op.create_index("ix_kb_documents_kb", "kb_documents", ["tenant_id", "knowledge_base_id", "status"])

    op.create_table(
        "kb_document_blobs",
        sa.Column("document_id", UUID, sa.ForeignKey("kb_documents.id", ondelete="CASCADE"), primary_key=True),
        _tenant(),
        sa.Column("content", sa.LargeBinary(), nullable=False),
    )

    op.create_table(
        "kb_chunks",
        sa.Column("id", UUID, primary_key=True),
        _tenant(),
        sa.Column("knowledge_base_id", UUID, sa.ForeignKey("knowledge_bases.id", ondelete="CASCADE"), nullable=False),
        sa.Column("document_id", UUID, sa.ForeignKey("kb_documents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("page_start", sa.Integer(), nullable=True),
        sa.Column("page_end", sa.Integer(), nullable=True),
        sa.Column("section", sa.String(512), nullable=True),
        sa.Column("char_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("metadata", JSONB, nullable=False, server_default="{}"),
        sa.Column("embedding_model", sa.String(128), nullable=False),
        _ts("created_at"),
        sa.UniqueConstraint("document_id", "chunk_index", name="uq_kb_chunk_index"),
    )
    # pgvector column (no native Alembic type); dimension comes from EMBEDDING_DIMENSIONS
    op.execute(f"ALTER TABLE kb_chunks ADD COLUMN embedding vector({dims}) NOT NULL")
    op.create_index("ix_kb_chunks_scope", "kb_chunks", ["tenant_id", "knowledge_base_id"])
    op.create_index("ix_kb_chunks_document", "kb_chunks", ["document_id"])
    op.create_index("ix_kb_chunks_hash", "kb_chunks", ["tenant_id", "content_hash", "embedding_model"])
    # cosine HNSW index (queries use the <=> operator)
    op.execute(
        "CREATE INDEX ix_kb_chunks_embedding_hnsw ON kb_chunks "
        "USING hnsw (embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64)"
    )

    # M7 placeholder: assignments now reference real knowledge bases.
    op.execute(
        "DELETE FROM agent_knowledge_bases WHERE knowledge_base_id NOT IN (SELECT id FROM knowledge_bases)"
    )
    op.create_foreign_key(
        "fk_agent_kb_knowledge_base", "agent_knowledge_bases", "knowledge_bases",
        ["knowledge_base_id"], ["id"], ondelete="CASCADE",
    )

    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} "
            "USING (tenant_id = current_setting('app.current_tenant_id', true)::uuid) "
            "WITH CHECK (tenant_id = current_setting('app.current_tenant_id', true)::uuid)"
        )


def downgrade() -> None:
    op.drop_constraint("fk_agent_kb_knowledge_base", "agent_knowledge_bases", type_="foreignkey")
    for table in reversed(TABLES):
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table}")
        op.drop_table(table)
    # the extension is left installed (other schemas may use it)
