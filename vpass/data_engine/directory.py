"""Field dictionary index. Input rows are metadata only, never patient values."""

import csv
from contextlib import closing
from pathlib import Path
import os, sqlite3, uuid, unicodedata, re

FIELDS = ("field_id", "label", "aliases", "source", "unit", "timing", "role")


def clean(value):
    return unicodedata.normalize("NFKC", str(value or "")).lower().strip()


def build_dictionary(path, rows):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(uuid.uuid4().hex + ".building")

    def records():
        for row in rows:
            vals = [str(row.get(f) or "").strip() for f in FIELDS]
            if not vals[0] or not vals[1] or not vals[3] or any(len(s) > 500 for s in vals):
                raise ValueError("目录需要有效的 field_id、label 和 source，各项最多 500 字")
            yield (*vals, clean(" ".join(vals[:4])))

    try:
        with closing(sqlite3.connect(tmp)) as db:
            db.execute(
                "CREATE TABLE fields (field_id TEXT PRIMARY KEY, label, aliases, source, unit, timing, role, terms)"
            )
            db.executemany("INSERT INTO fields VALUES (?,?,?,?,?,?,?,?)", records())
            n = db.execute("SELECT COUNT(*) FROM fields").fetchone()[0]
            if not n:
                raise ValueError("空目录")
            try:
                db.execute(
                    "CREATE VIRTUAL TABLE idx USING fts5(terms,content='fields',content_rowid='rowid',tokenize='trigram')"
                )
            except sqlite3.OperationalError:
                pass  # substring fallback on SQLite builds without trigram
            else:
                db.execute("INSERT INTO idx(idx) VALUES('rebuild')")
            db.commit()
        os.replace(tmp, path)
        return n
    finally:
        tmp.unlink(missing_ok=True)


def search(path, query, limit=20):
    tokens = [clean(s) for s in re.split(r"[\s,，]+", query.strip()) if s]
    if not tokens or not Path(path).exists():
        return []
    if len(tokens) > 8 or len(query) > 150:
        raise ValueError("请缩短检索词")
    with closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)) as db:
        terms = [t for t in tokens if len(t) >= 3]
        base = "SELECT " + ",".join(FIELDS) + " FROM fields WHERE "
        args = []
        if terms and db.execute("SELECT 1 FROM sqlite_master WHERE name='idx'").fetchone():
            base += "rowid IN (SELECT rowid FROM idx WHERE idx MATCH ?) AND "
            args.append(" AND ".join('"' + t.replace('"', '""') + '"' for t in terms))
        base += " AND ".join("instr(terms,?)>0" for _ in tokens)
        q = (
            base
            + " ORDER BY CASE WHEN lower(field_id)=? OR lower(label)=? THEN 0 ELSE 1 END,length(label),field_id LIMIT ?"
        )
        return [
            dict(zip(FIELDS, r))
            for r in db.execute(q, (*args, *tokens, tokens[0], tokens[0], min(100, max(1, limit))))
        ]


def project_parquet(source, columns, dest):
    """Stream only selected columns. No materialization of a full wide matrix."""
    import pyarrow.dataset as ds
    import pyarrow.parquet as pq

    if not columns or len(columns) > 256 or len(set(columns)) != len(columns):
        raise ValueError("请指定 1 至 256 个不重复的已确认字段")
    dataset = ds.dataset(str(source), format="parquet")
    if set(columns) - set(dataset.schema.names):
        raise ValueError("数据源缺少指定字段")
    rows = 0
    with Path(dest).open("xb") as fp, pq.ParquetWriter(
        fp, dataset.schema.empty_table().select(columns).schema
    ) as wr:
        for batch in dataset.to_batches(columns=columns, batch_size=16384):
            wr.write_batch(batch)
            rows += len(batch)
    return rows
