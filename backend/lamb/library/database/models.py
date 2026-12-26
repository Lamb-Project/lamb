"""SQLAlchemy ORM models for the Library Manager database."""

from datetime import UTC, datetime

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, deferred, relationship


class Base(DeclarativeBase):
    """Base class for all ORM models."""


def _utcnow() -> datetime:
    """Return current UTC datetime (timezone-aware)."""
    return datetime.now(UTC)


class Organization(Base):
    """Lightweight org record — LAMB is the source of truth for orgs."""

    __tablename__ = "organizations"

    id = Column(String, primary_key=True)
    name = Column(String, nullable=False)
    created_at = Column(DateTime, nullable=False, default=_utcnow)

    libraries = relationship(
        "Library", back_populates="organization", cascade="all, delete-orphan"
    )


class Library(Base):
    """A named document repository within an organization."""

    __tablename__ = "libraries"
    __table_args__ = (
        UniqueConstraint("organization_id", "name", name="uq_library_org_name"),
    )

    id = Column(String, primary_key=True)
    organization_id = Column(
        String, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    name = Column(String, nullable=False)
    import_config = Column(Text, nullable=True)  # JSON
    created_at = Column(DateTime, nullable=False, default=_utcnow)

    organization = relationship("Organization", back_populates="libraries")
    items = relationship(
        "ContentItem", back_populates="library", cascade="all, delete-orphan"
    )


class ContentItem(Base):
    """A single imported document stored in the structured repository."""

    __tablename__ = "content_items"
    __table_args__ = (Index("idx_items_digest", "library_id", "content_sha256"),)

    id = Column(String, primary_key=True)
    library_id = Column(String, ForeignKey("libraries.id", ondelete="CASCADE"), nullable=False)
    organization_id = Column(
        String, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    title = Column(String, nullable=False)
    source_type = Column(String, nullable=False)  # 'file', 'url', 'youtube'
    original_filename = Column(String, nullable=True)
    content_type = Column(String, nullable=True)  # MIME type
    file_size = Column(Integer, nullable=True)
    source_url = Column(String, nullable=True)  # For URL/YouTube sources
    # Of the uploaded file. Empty for items from before 1.0 until an upload of the same size needs it.
    content_sha256 = Column(String, nullable=True)

    # Structured content paths (relative to CONTENT_DIR/{org}/{lib}/{item}/)
    base_path = Column(String, nullable=False)
    original_path = Column(String, nullable=True)
    full_markdown_path = Column(String, nullable=True)
    page_count = Column(Integer, nullable=False, default=0)
    image_count = Column(Integer, nullable=False, default=0)

    # Source reference (JSON)
    source_ref = Column(Text, nullable=True)

    # Permalink base: /docs/{org}/{lib}/{item}
    permalink_base = Column(String, nullable=False)

    # Full metadata.json content (JSON, includes permalinks)
    metadata_ = Column("metadata", Text, nullable=True)

    # Import details
    import_plugin = Column(String, nullable=False)
    import_params = Column(Text, nullable=True)  # JSON

    # Status tracking
    status = Column(String, nullable=False, default="pending")
    error_message = Column(Text, nullable=True)
    processing_stats = Column(Text, nullable=True)  # JSON

    # Timestamps
    created_at = Column(DateTime, nullable=False, default=_utcnow)
    updated_at = Column(DateTime, nullable=False, default=_utcnow, onupdate=_utcnow)

    library = relationship("Library", back_populates="items")
    images = relationship(
        "ContentImage", back_populates="content_item", cascade="all, delete-orphan"
    )


class ContentImage(Base):
    """An image extracted during document import."""

    __tablename__ = "content_images"

    id = Column(String, primary_key=True)
    content_item_id = Column(
        String, ForeignKey("content_items.id", ondelete="CASCADE"), nullable=False
    )
    image_path = Column(String, nullable=False)
    llm_description = Column(Text, nullable=True)
    page_number = Column(Integer, nullable=True)
    created_at = Column(DateTime, nullable=False, default=_utcnow)

    content_item = relationship("ContentItem", back_populates="images")


class DocumentSummary(Base):
    """What a document is about, in a few lines. The row is also its job. Without a row there is no summary."""

    __tablename__ = "document_summaries"
    __table_args__ = (Index("idx_document_summaries_due", "status", "next_attempt"),)

    item_id = Column(String, ForeignKey("content_items.id", ondelete="CASCADE"), primary_key=True)
    status = Column(String, nullable=False, default="pending")  # pending, processing, ready, failed
    text = Column(Text, nullable=True)
    # A teacher wrote or corrected it.
    corrected = Column(Boolean, nullable=False, default=False)
    problem = Column(String, nullable=True)
    attempts = Column(Integer, nullable=False, default=0)
    next_attempt = Column(DateTime, nullable=False, default=_utcnow)


class ImportJob(Base):
    """Persistent record of an import task for the async worker queue.

    Jobs are written to SQLite so they survive service restarts.
    The async worker loop picks up pending jobs and processes them.
    """

    __tablename__ = "import_jobs"

    id = Column(String, primary_key=True)
    content_item_id = Column(String, nullable=False)
    library_id = Column(String, nullable=False)
    organization_id = Column(String, nullable=False)

    # Import parameters
    source_type = Column(String, nullable=False)  # 'file', 'url', 'youtube'
    plugin_name = Column(String, nullable=False)
    plugin_params = Column(Text, nullable=True)  # JSON
    # API keys are held in memory only (tasks.worker._job_api_keys dict),
    # never persisted to this table.

    # Source data
    source_path = Column(String, nullable=True)  # Local file path (for file uploads)
    source_url = Column(String, nullable=True)  # URL (for url/youtube imports)
    title = Column(String, nullable=False)

    # Status
    status = Column(String, nullable=False, default="pending")
    # pending, processing, completed, failed
    error_message = Column(Text, nullable=True)
    attempts = Column(Integer, nullable=False, default=0)

    # Timestamps
    created_at = Column(DateTime, nullable=False, default=_utcnow)
    updated_at = Column(DateTime, nullable=False, default=_utcnow, onupdate=_utcnow)
    started_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)


class FileCleanup(Base):
    """Pending deletions survive restart. Completed receipts drop all target fields."""
    __tablename__ = "file_cleanup"
    __table_args__ = (
        Index("idx_cleanup_due", "completed_at", "next_attempt"),
        Index("idx_cleanup_target", "library_id", "item_id"),
    )
    id = Column(String, primary_key=True)
    organization_id = Column(String, nullable=True)
    library_id = Column(String, nullable=True)
    item_id = Column(String, nullable=True)
    uploads = Column(Text, nullable=True)
    attempts = Column(Integer, nullable=False, default=0)
    requested_at = Column(DateTime, nullable=False, default=_utcnow)
    next_attempt = Column(DateTime, nullable=False, default=_utcnow)
    completed_at = Column(DateTime, nullable=True)


# --- Knowledge Bases (lamb.knowledge) ---
# They live with the documents they use: one backup, and deleting a document
# removes its passages in the same transaction.


class KnowledgeBase(Base):
    """Its name, owner and sharing are in LAMB's kb_registry, under the same ID."""

    __tablename__ = "knowledge_bases"

    id = Column(String, primary_key=True)
    organization_id = Column(String, nullable=False)
    created_at = Column(DateTime, nullable=False, default=_utcnow)


class KnowledgeBuild(Base):
    """One complete set of passages with one model. A rebuild fills a second one before it replaces the first."""

    __tablename__ = "knowledge_builds"
    __table_args__ = (Index("idx_knowledge_builds_base", "knowledge_base_id", "active"),)

    id = Column(Integer, primary_key=True)
    knowledge_base_id = Column(String, ForeignKey("knowledge_bases.id", ondelete="CASCADE"), nullable=False)
    settings = Column(Text, nullable=False)  # JSON: passage size and embedding model
    active = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, nullable=False, default=_utcnow)


class KnowledgeSource(Base):
    """A Library document in a build. The row is also its ingestion job."""

    __tablename__ = "knowledge_sources"
    __table_args__ = (
        UniqueConstraint("build_id", "item_id", name="uq_knowledge_source"),
        Index("idx_knowledge_sources_item", "item_id"),
        Index("idx_knowledge_sources_due", "status", "next_attempt"),
    )

    id = Column(Integer, primary_key=True)
    build_id = Column(Integer, ForeignKey("knowledge_builds.id", ondelete="CASCADE"), nullable=False)
    item_id = Column(String, ForeignKey("content_items.id", ondelete="CASCADE"), nullable=False)
    status = Column(String, nullable=False, default="pending")  # pending, processing, ready, failed
    problem = Column(String, nullable=True)
    attempts = Column(Integer, nullable=False, default=0)
    next_attempt = Column(DateTime, nullable=False, default=_utcnow)
    passage_count = Column(Integer, nullable=False, default=0)
    dimensions = Column(Integer, nullable=True)
    # Set when the document was corrected after these passages, which answer until new ones replace them.
    changed_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=_utcnow)
    updated_at = Column(DateTime, nullable=False, default=_utcnow, onupdate=_utcnow)
    # One float32 row for each passage, in order. Last, so that listing sources does not read it.
    vectors = deferred(Column(LargeBinary, nullable=True))


class KnowledgePassage(Base):
    __tablename__ = "knowledge_passages"

    source_id = Column(Integer, ForeignKey("knowledge_sources.id", ondelete="CASCADE"), primary_key=True)
    position = Column(Integer, primary_key=True)
    text = Column(Text, nullable=False)
    headings = Column(Text, nullable=True)  # JSON
    first_page = Column(Integer, nullable=True)
    last_page = Column(Integer, nullable=True)


# Indexes for common query patterns
Index("idx_content_items_library", ContentItem.library_id)
Index("idx_content_items_org", ContentItem.organization_id)
Index("idx_content_items_status", ContentItem.status)
Index("idx_content_images_item", ContentImage.content_item_id)
Index("idx_import_jobs_status", ImportJob.status)
Index("idx_import_jobs_status_created", ImportJob.status, ImportJob.created_at)
Index("idx_import_jobs_item", ImportJob.content_item_id)
