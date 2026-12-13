"""Merge text and dictionaries for this server only. Do not import participant files."""

from contextlib import closing
from pathlib import Path
import csv
import os
import sqlite3
import tempfile
import threading
import re

from .store import DriveError, MAX_DOC, kind


def text_pages(path, fmt):
    if fmt == "pdf":
        from pypdf import PdfReader

        with path.open("rb") as f:
            pdf = PdfReader(f)
            if pdf.is_encrypted:
                raise DriveError("加密 PDF 请先由获授权人员处理。")
            for page in pdf.pages:
                yield (page.extract_text() or "").strip()
        return
    with path.open("r", encoding="utf-8-sig") as f:
        while buf := f.read(5000):
            if "\0" in buf:
                raise DriveError("知识文本需要 UTF-8 编码。")
            yield buf.strip()


def fields(path):
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        rows = csv.DictReader(f)
        if rows.fieldnames != ["variable", "label", "kind", "missing"]:
            raise DriveError("字典表头须为 variable,label,kind,missing。")
        seen = set()
        for row in rows:
            if None in row or any(x is None or len(x) > 500 or "\0" in x for x in row.values()):
                raise DriveError("字典行不完整或单元格过长。")
            key = row["variable"].strip().casefold()
            if not key or key in seen or not row["label"].strip():
                raise DriveError("字典须包含不重复的字段名和非空标签。")
            seen.add(key)
            yield tuple(s.strip() for s in row.values())
        if not seen:
            raise DriveError("字典没有字段。")


def preflight(rec, path):
    group = kind(rec.id)
    if group == "DS":
        # Dataset parsing belongs to the existing analysis pipeline, never the KB.
        return
    if group == "DD":
        for _ in fields(path):
            pass
    else:
        found = False
        for page in text_pages(path, rec.format):
            found |= bool(re.search(r"[一-鿿]{2}|[a-zA-Z0-9]{2}", page))
        if not found:
            raise DriveError("未提取到可检索文本。扫描件请先在机构内完成 OCR。")


BOOKS = """
create table books(doc text primary key,name text,sha text,pages integer,core integer,ocr integer,native integer,empty integer);
create table pages(id integer primary key,doc text,page integer,title text,body text,mode text,unique(doc,page));
create virtual table ft using fts5(terms,content='');
"""
FIELDS = """
create table fields(db text,src text,variable text collate nocase,label text,kind text,missing text);
create table sources(db text primary key,sha text,n integer);
create index by_source on fields(db,variable);
create index by_name on fields(variable);
create virtual table vocab using fts5(variable,label,content=fields,tokenize='unicode61');
"""


def add_text(c, rec, path):
    from vpass.library.search import words

    doc = rec.sha256[:12]
    found = c.execute("select sha from books where doc=?", (doc,)).fetchone()
    if found:
        if found[0] != rec.sha256:
            raise DriveError("索引编号冲突。")
        return
    n = empty = 0
    title = f"{rec.id} v{rec.revision} · {rec.title}"
    for n, body in enumerate(text_pages(path, rec.format), 1):
        rid = c.execute(
            "insert into pages(doc,page,title,body,mode) values(?,?,?,?,?)",
            (doc, n, title, body, "text" if body else "no_text"),
        ).lastrowid
        c.execute("insert into ft(rowid,terms) values(?,?)", (rid, " ".join(words(body))))
        empty += not body
    if n == empty:
        raise DriveError("文档无可用文字。")
    # Team notes must never silently become the reviewed core reference.
    c.execute("insert into books values(?,?,?,?,0,0,?,?)", (doc, title, rec.sha256, n, n - empty, empty))


def add_fields(c, rec, path):
    name = rec.id.lower()
    n = 0
    for n, row in enumerate(fields(path), 1):
        rid = c.execute("insert into fields values(?,?,?,?,?,?)", (name, f"v{rec.revision}", *row)).lastrowid
        c.execute("insert into vocab(rowid,variable,label) values(?,?,?)", (rid, *row[:2]))
    c.execute("insert into sources values(?,?,?)", (name, rec.sha256, n))


class Library:
    def __init__(self, drive, cache, base=None):
        self.drive, self.cache, self.base = drive, Path(cache), base
        self.lock = threading.Lock()
        self.indexed = {}

    def refresh(self, group=None):
        with self.lock:
            rows = self.drive.latest()
            for name, kinds, schema, add in (
                ("books.sqlite", ("BK", "KB"), BOOKS, add_text),
                ("fields.sqlite", ("DD",), FIELDS, add_fields),
            ):
                if group and group not in kinds:
                    continue
                docs = [r for r in rows if kind(r.id) in kinds]
                with tempfile.TemporaryDirectory(dir=self.cache) as temp:
                    out = Path(temp) / name
                    with closing(sqlite3.connect(out)) as c:
                        c.execute("pragma temp_store=memory")
                        if self.base and (self.base / name).is_file():
                            with closing(
                                sqlite3.connect((self.base / name).as_uri() + "?mode=ro", uri=True)
                            ) as src:
                                src.backup(c)
                        else:
                            c.executescript(schema)
                        for rec in docs:
                            path = Path(temp) / ("input." + rec.format)
                            with path.open("wb") as out_file:
                                self.drive.verify(rec, out_file, MAX_DOC)
                            add(c, rec, path)
                            path.unlink()
                        c.commit()
                    os.replace(out, self.cache / name)
                self.indexed = {
                    **{k: v for k, v in self.indexed.items() if kind(k) not in kinds},
                    **{r.id: r.sha256 for r in docs},
                }
