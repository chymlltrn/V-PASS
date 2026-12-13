"""Read-only import support. No direct SQL endpoint."""
import re
FORBIDDEN_SQL_RE = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|REPLACE|ATTACH|DETACH|VACUUM|REINDEX|PRAGMA)\b",
    re.IGNORECASE,
)
COUNT_COL_HINT_RE = re.compile(r"(count|cnt|events|cases|deaths|num|total|人数|例数)", re.IGNORECASE)


