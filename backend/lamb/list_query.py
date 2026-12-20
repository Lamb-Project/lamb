"""Bounded list queries. Column names and scope clauses always come from the caller."""
from contextlib import nullcontext
from threading import Lock
import unicodedata


# SQLite calls Python for each row in a Unicode search. Concurrent scans in
# the same process spend most of their time handing the GIL between threads.
# These list handlers are synchronous. Wait before opening a read transaction
# and release on every exit, including a failed page after a successful count.
_search_lock = Lock()


def search_slot(*terms):
    """Only filtered scans that use lamb_match share this process-local lock."""
    return _search_lock if any(str(term or "").strip() for term in terms) else nullcontext()


def folded(value):
    """SQLite's default case-insensitive comparison covers ASCII only."""
    text = value if isinstance(value, str) else str(value or "")
    return text.casefold() if text.isascii() else unicodedata.normalize("NFC", text).casefold()


def search_terms(connection, columns, search, conditions):
    term = folded(search).strip()
    if not term:
        return False

    def matches(first, second=None):
        # A literal substring, never a pattern. Compare fields independently.
        return term in folded(first) or (second is not None and term in folded(second))

    # Rubrics can have three different terms in the same statement. Bind
    # each once here, without decoding it from SQLite for every field.
    fn = f"lamb_match_{len(conditions)}"
    connection.create_function(fn, -1, matches, deterministic=True)
    # Pair short fields. Avoid decoding potentially long prompt text for a name match.
    pairs = [", ".join(columns[i:i+2]) for i in range(0, len(columns), 2)]
    conditions.append("(" + " OR ".join(f"{fn}({pair})" for pair in pairs) + ")")
    return True


def page_filter(conn, source, where, args, identity, order, limit, offset, filtered):
    """Find a count and a bounded detail filter on the caller's read snapshot.

    The private temporary table lives on this connection only. SQLite assigns
    its rowids in SELECT order, starting at one. Store integer IDs only. Use
    a range seek even for the last page, then order just those details again.
    """
    if not filtered:
        total = conn.execute(f"SELECT COUNT(*) {source} {where}", args).fetchone()[0]
        return total, f"{where} ORDER BY {order} LIMIT ? OFFSET ?", (*args, limit, offset)
    conn.execute(f"CREATE TEMP TABLE list_hit AS SELECT {identity} AS item {source} {where} ORDER BY {order}", args)
    total = conn.execute("SELECT COUNT(*) FROM temp.list_hit").fetchone()[0]
    return (total, f"WHERE {identity} IN (SELECT item FROM temp.list_hit WHERE rowid > ? ORDER BY rowid LIMIT ?) "
            f"ORDER BY {order}", (offset, limit))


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
