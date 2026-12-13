"""Build and atomically publish a Chinese bigram index. No unverified page placeholders."""

from pathlib import Path
import argparse, json, os, re, sys, sqlite3, hashlib, tempfile, collections

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from vpass.library.search import words, BASE, CORE


def build(base, partial=False):
    shelf = json.loads((base / "shelf.json").read_text("utf8"))
    receipt = {
        "files": len(shelf),
        "declared_pages": sum(i["pages"] for i in shelf),
        "books": [],
        "aliases": [x["name"] for x in shelf if "alias" in x],
    }
    with tempfile.TemporaryDirectory(dir=base) as d:
        path = Path(d) / "books.sqlite"
        c = sqlite3.connect(path)
        c.executescript(
            """
        pragma journal_mode=OFF;
        create table books(doc text primary key,name text,sha text,pages integer,core integer,ocr integer,native integer,empty integer);
        create table pages(id integer primary key,doc text,page integer,title text,body text,mode text,unique(doc,page));
        create virtual table ft using fts5(terms,content='');
        """
        )
        for item in shelf:
            if "alias" in item:
                continue
            fingerprint = item["sha"]
            doc = fingerprint[:12]
            n = item["pages"]
            folder = base / "pages" / fingerprint
            if partial and len(list(folder.glob("*.json"))) != n:
                continue
            stats = collections.Counter()
            empty = []
            low = []
            h = hashlib.sha256()
            titles = {p: title for level, title, p in item["toc"] if not re.fullmatch(r"[\d\s]+", title)}
            title = ""
            for pg in range(1, n + 1):
                record = json.loads((folder / f"{pg:04}.json").read_text("utf8"))
                if record["source"] != fingerprint or record["page"] != pg:
                    raise ValueError("索引来源不匹配")
                txt = record["text"]
                mode = record["mode"]
                stats[mode] += 1
                if not txt:
                    empty.append(pg)
                if len(txt) < 80:
                    low.append(pg)
                h.update((str(pg) + "\0" + txt + "\0").encode("utf8"))
                title = titles.get(pg, title)
                rid = c.execute(
                    "insert into pages(doc,page,title,body,mode) values(?,?,?,?,?)",
                    (doc, pg, title, txt, mode),
                ).lastrowid
                c.execute("insert into ft(rowid,terms) values(?,?)", (rid, " ".join(words(txt))))
            c.execute(
                "insert into books values(?,?,?,?,?,?,?,?)",
                (
                    doc,
                    item["name"],
                    fingerprint,
                    n,
                    int(item["name"].startswith(CORE)),
                    stats["ocr"],
                    stats["text"] + stats["manual"],
                    stats["no_text"],
                ),
            )
            receipt["books"].append(
                dict(
                    doc=doc,
                    name=item["name"],
                    pages=n,
                    mode=dict(stats),
                    empty=empty,
                    short_pages=low,
                    content_sha256=h.hexdigest(),
                    source_sha256=fingerprint,
                )
            )
            print(doc, n, dict(stats), flush=True)
        c.execute("insert into ft(ft) values('optimize')")
        c.commit()
        receipt["indexed_pages"] = c.execute("select count(*) from pages").fetchone()[0]
        receipt["searchable_pages"] = c.execute("select count(*) from pages where length(body)>0").fetchone()[
            0
        ]
        assert receipt["indexed_pages"] and c.execute("pragma quick_check").fetchone()[0] == "ok"
        c.close()
        os.replace(path, base / "books.sqlite")
    (base / "coverage.json").write_text(json.dumps(receipt, indent=2, ensure_ascii=False), encoding="utf8")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--partial", action="store_true")
    p.add_argument("--base", type=Path, default=BASE)
    a = p.parse_args()
    build(a.base, a.partial)
