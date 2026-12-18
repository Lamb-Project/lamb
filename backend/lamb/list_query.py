"""Bounded list queries. Column names and scope clauses always come from the caller."""
from contextlib import nullcontext
from threading import Lock
import unicodedata


# SQLite calls Python for every field in a Unicode search. Concurrent scans in
# the same process spend most of their time handing the GIL between threads.
# These list handlers are synchronous. Wait before opening a read transaction
# and release on every exit, including a failed page after a successful count.
_search_lock = Lock()


def search_slot(*terms):
    """Only filtered scans that use lamb_fold share this process-local lock."""
    return _search_lock if any(str(term or "").strip() for term in terms) else nullcontext()


def folded(value):
    """SQLite's default case-insensitive comparison covers ASCII only."""
    return unicodedata.normalize("NFC", str(value or "")).casefold()


def search_terms(connection, columns, search, conditions, params):
    term = folded(search).strip()
    if not term:
        return
    connection.create_function("lamb_fold", 1, folded, deterministic=True)
    # A name containing % or _ is a literal substring, never a search pattern.
    conditions.append("(" + " OR ".join(f"instr(lamb_fold({col}), ?)>0" for col in columns) + ")")
    params.extend([term] * len(columns))


def order_clause(fields, sort_by, direction, tie_break):
    if sort_by not in fields or direction not in ("asc", "desc"):
        raise ValueError("Invalid sort field or order")
    column = fields[sort_by]
    primary = f"{column} {direction.upper()}"
    return primary if column == tie_break else f"{primary}, {tie_break} {direction.upper()}"


def window(limit, offset, *, maximum=100):
    if type(limit) is not int or type(offset) is not int or not (1 <= limit <= maximum) or not (0 <= offset < 2**63):
        raise ValueError("Invalid page size or offset")
    return limit, offset


def page_data(items, total, limit, offset, filters, sort_by, direction):
    """Opt-in envelope for existing clients. Avoid returning each resource twice."""
    return {
        "success": True,
        "data": items,
        "pagination": {"total": total, "limit": limit, "offset": offset,
                       "page": offset // limit + 1, "total_pages": (total + limit - 1) // limit,
                       "has_next": offset + limit < total, "has_prev": offset > 0},
        "filters_applied": {k: v for k, v in filters.items() if v is not None and v != ""},
        "sort": {"field": sort_by, "order": direction},
    }
