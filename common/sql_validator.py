import re
from typing import Any, Dict, List, Optional, Sequence
from common import db_repository as db
import pyodbc

BLOCKED_KEYWORDS_PATTERNS: List[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\binsert\b"), "insert"),
    (re.compile(r"\bupdate\b"), "update"),
    (re.compile(r"\bdelete\b"), "delete"),
    (re.compile(r"\bdrop\b"), "drop"),
    (re.compile(r"\bcreate\b"), "create"),
    (re.compile(r"\balter\b"), "alter"),
    (re.compile(r"\btruncate\b"), "truncate"),
    (re.compile(r"\bexec\b"), "exec"),
    (re.compile(r"\bexecute\b"), "execute"),
    (re.compile(r"\buse\b"), "use"),
    (re.compile(r"\bsp_\b"), "sp_"),
    (re.compile(r"\bxp_\b"), "xp_"),
    (re.compile(r"\binto\b"), "into"),
    (re.compile(r"\brevoke\b"), "revoke"),
    (re.compile(r"\bgrant\b"), "grant"),
    (re.compile(r"\bbackup\b"), "backup"),
    (re.compile(r"\brestore\b"), "restore"),
    (re.compile(r"\bwaitfor\b"), "waitfor"),
]


def escape_sql_string(value: str) -> str:
    return value.replace("'", "''")


def sql_string_literal(value: str) -> str:
    return f"'{escape_sql_string(value)}'"


def quote_identifier_part(name: str) -> str:
    trimmed = name.strip()

    if not trimmed:
        raise ValueError("SQL identifiers cannot be empty")

    if re.search(r"[\u0000-\u001F\u007F]", trimmed):
        raise ValueError("SQL identifier contains control characters")

    return f"[{trimmed.replace(']', ']]')}]"


def strip_leading_comments(sql: str) -> str:
    cleaned = sql.lstrip()
    while True:
        if cleaned.startswith("--"):
            newline_idx = cleaned.find("\n")
            if newline_idx == -1:
                return ""
            cleaned = cleaned[newline_idx + 1 :].lstrip()
        elif cleaned.startswith("/*"):
            end_idx = cleaned.find("*/")
            if end_idx == -1:
                raise ValueError("Unterminated block comment in SQL query")
            cleaned = cleaned[end_idx + 2 :].lstrip()
        else:
            return cleaned


def validate_query(query: str) -> None:
    if not isinstance(query, str) or not query.strip():
        raise ValueError("Query must be a non-empty string")

    normalized_query = strip_leading_comments(query).lower()

    while normalized_query.endswith(";"):
        normalized_query = normalized_query[:-1].rstrip()

    starts_with_select = re.match(r"^select\b", normalized_query) is not None
    starts_with_cte = (
        re.match(r"^with\s+[\w\s,()=<>.-]+\bas\s*\(", normalized_query) is not None
        and re.search(r"\bselect\b", normalized_query) is not None
    )

    if not (starts_with_select or starts_with_cte):
        raise ValueError("Only SELECT queries are allowed!")

    for pattern, keyword in BLOCKED_KEYWORDS_PATTERNS:
        if pattern.search(normalized_query):
            raise ValueError(f"Query contains blocked keyword: {keyword}")


def execute_query(
    query: str,
    connection: Optional[pyodbc.Connection] = None,
    params: Sequence[Any] = ()
) -> List[Dict[str, Any]]:
    return db.fetch_all(
        query=query,
        connection=connection,
        params=params,
        validator=validate_query
    )