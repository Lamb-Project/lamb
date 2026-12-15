"""Owned collection pages. Retrieve only summary fields, with no embedding configuration."""
import unicodedata

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from .models import Collection, FileRegistry, FileStatus


def _fold(value):
    return unicodedata.normalize("NFC", value or "").casefold()


def collection_page(db: Session, owner: str, search: str | None, sort_by: str, sort_order: str,
                    limit: int, offset: int) -> dict:
    if not owner or sort_order not in ("asc", "desc") or not (1 <= limit <= 100 and 0 <= offset < 2**63):
        raise ValueError("Invalid collection page")
    # Keep both the count and the results in one SQLite read transaction, even
    # when using the default sqlite3 driver mode which defers BEGIN for reads.
    connection = db.connection()
    driver = connection.connection.driver_connection
    if not driver.in_transaction:
        connection.exec_driver_sql("BEGIN")
    criteria = [Collection.owner == owner]
    term = _fold(search).strip()
    if term:
        driver.create_function("kb_fold", 1, _fold, deterministic=True)
        criteria.append(or_(func.instr(func.kb_fold(Collection.name), term) > 0,
                            func.instr(func.kb_fold(Collection.description), term) > 0))

    # FileRegistry.document_count counts indexed documents (chunks). A failed,
    # deleted or unfinished job does not contribute to this collection's count.
    count = (select(func.coalesce(func.sum(FileRegistry.document_count), 0))
             .where(FileRegistry.collection_id == Collection.id, FileRegistry.status == FileStatus.COMPLETED)
             .correlate(Collection).scalar_subquery())
    fields = {"name": Collection.name.collate("NOCASE"), "created_at": Collection.creation_date,
              "document_count": count}
    if sort_by not in fields:
        raise ValueError("Invalid collection sort field")
    order = [fields[sort_by], Collection.id]
    order = [field.desc() if sort_order == "desc" else field.asc() for field in order]
    total = db.scalar(select(func.count()).select_from(Collection).where(*criteria))
    query = (select(Collection.id, Collection.owner, Collection.name, Collection.description,
                    Collection.creation_date, count.label("document_count"))
             .where(*criteria).order_by(*order).limit(limit).offset(offset))
    return {"total": total, "items": [dict(row) for row in db.execute(query).mappings()]}
