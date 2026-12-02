"""Parameterized catalog search parsing, escaping, and relevance ordering."""
from __future__ import annotations

MAX_QUERY_LENGTH = 200
MAX_SEARCH_WORDS = 8

_LIKE_ESCAPE = r"ESCAPE '\'"


def escape_like(value: str) -> str:
    """Escape backslash and LIKE wildcards (% and _) for PostgreSQL ILIKE."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def normalize_query(raw_query: str | None) -> tuple[str, list[str], bool]:
    """Normalize whitespace and validate query length and token count.

    Returns (normalized_query, words, is_valid).
    An empty/whitespace-only query is valid with no words (shows full catalog).
    An over-limit or NUL-containing query is invalid (must not return full catalog).
    """
    raw = raw_query or ""
    trimmed = raw.strip()
    if not trimmed:
        return "", [], True
    if "\x00" in trimmed:
        return trimmed.replace("\x00", ""), [], False

    words = trimmed.split()
    normalized = " ".join(words)
    if len(normalized) > MAX_QUERY_LENGTH or len(words) > MAX_SEARCH_WORDS:
        return normalized, [], False
    return normalized, words, True


def build_catalog_search(
    raw_query: str | None,
    *,
    sort: str = "price_asc",
    fallback_order_by: str = "p.price ASC, p.product_id ASC",
) -> tuple[list[str], list[str], str, list[str]]:
    """Build parameterized WHERE clauses and ORDER BY clause for catalog search.

    Returns (where_clauses, where_args, order_by_sql, order_args).
    """
    default_order = f"CASE p.status WHEN 'Available' THEN 0 ELSE 1 END, {fallback_order_by}"
    normalized, words, is_valid = normalize_query(raw_query)
    if not is_valid:
        return ["1 = 0"], [], default_order, []
    if not words:
        return [], [], default_order, []

    where_clauses: list[str] = []
    where_args: list[str] = []
    escaped_words = [escape_like(word) for word in words]

    for escaped in escaped_words:
        pattern = f"%{escaped}%"
        where_clauses.append(
            f"(p.product_name ILIKE ? {_LIKE_ESCAPE}"
            f" OR p.description ILIKE ? {_LIKE_ESCAPE}"
            f" OR c.category_name ILIKE ? {_LIKE_ESCAPE}"
            f" OR s.full_name ILIKE ? {_LIKE_ESCAPE})"
        )
        where_args.extend([pattern, pattern, pattern, pattern])

    # Respect explicit non-default sort choices (price_desc, newest).
    if sort in ("price_desc", "newest"):
        return where_clauses, where_args, default_order, []

    escaped_full = escape_like(normalized)
    name_all_words_sql = " AND ".join(f"p.product_name ILIKE ? {_LIKE_ESCAPE}" for _ in escaped_words)
    name_word_score_sql = " + ".join(
        f"CASE WHEN p.product_name ILIKE ? {_LIKE_ESCAPE} THEN 1 ELSE 0 END"
        for _ in escaped_words
    )
    meta_all_words_sql = " AND ".join(
        f"(c.category_name ILIKE ? {_LIKE_ESCAPE} OR s.full_name ILIKE ? {_LIKE_ESCAPE})"
        for _ in escaped_words
    )

    order_by_sql = (
        "CASE p.status WHEN 'Available' THEN 0 ELSE 1 END, "
        f"CASE WHEN p.product_name ILIKE ? {_LIKE_ESCAPE} THEN 0 ELSE 1 END, "
        f"CASE WHEN p.product_name ILIKE ? {_LIKE_ESCAPE} THEN 0 ELSE 1 END, "
        f"CASE WHEN p.product_name ILIKE ? {_LIKE_ESCAPE} THEN 0 ELSE 1 END, "
        f"CASE WHEN ({name_all_words_sql}) THEN 0 ELSE 1 END, "
        f"({name_word_score_sql}) DESC, "
        f"CASE WHEN ({meta_all_words_sql}) THEN 0 ELSE 1 END, "
        f"{fallback_order_by}"
    )

    word_patterns = [f"%{escaped}%" for escaped in escaped_words]
    meta_patterns = [pattern for pattern in word_patterns for _ in range(2)]
    order_args = [
        escaped_full,
        f"{escaped_full}%",
        f"%{escaped_full}%",
        *word_patterns,
        *word_patterns,
        *meta_patterns,
    ]

    return where_clauses, where_args, order_by_sql, order_args
