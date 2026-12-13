"""Read the two PIG *metadata* catalogues. Never opens observations or runs PIG code."""

import argparse, csv, hashlib, io, json, os, sqlite3, zipfile, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT.parent / "V-PASS_本地知识库"
AGING = "charls elsa hrs klosa lasi mhas share".split()


def build(aging, icu, out):
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        path = Path(tmp) / "fields.sqlite"
        c = sqlite3.connect(path)
        c.executescript(
            """
        pragma journal_mode=OFF;
        create table fields(db text,src text,variable text collate nocase,label text,kind text,missing text);
        create table sources(db text primary key,sha text,n integer);
        """
        )
        manifest = {}

        def add(name, data, records):
            start = c.total_changes
            c.executemany("insert into fields values(?,?,?,?,?,?)", records)
            n = c.total_changes - start
            assert n
            h = hashlib.sha256(data).hexdigest()
            c.execute("insert into sources values(?,?,?)", (name, h, n))
            manifest[name] = {"fields": n, "sha256": h}
            print(name, n, flush=True)

        with zipfile.ZipFile(aging) as z:
            for db in AGING:
                content = z.read(f"seven-aging-pig-skill/data-store/dictionary/{db}/variables.csv")
                rows = csv.DictReader(io.TextIOWrapper(io.BytesIO(content), encoding="utf-8-sig", newline=""))
                add(
                    db,
                    content,
                    (
                        (db, r["file_id"], r["name"], r["label"], r["storage_type"], r["missing_values"])
                        for r in rows
                    ),
                )
        for db in ["mimic", "eicu", "inspire"]:
            content = (icu / "data-store" / "dictionary" / db / "tables.json").read_bytes()
            tables = json.loads(content)
            add(
                db,
                content,
                (
                    (db, t["table"], r["name"], r.get("description", ""), r["type"], "需核对来源")
                    for t in tables
                    for r in t["columns"]
                ),
            )
        c.executescript(
            """
        create index by_source on fields(db,variable);
        create index by_name on fields(variable);
        create virtual table vocab using fts5(variable,label,content=fields,tokenize="unicode61");
        insert into vocab(vocab) values('rebuild');
        """
        )
        c.commit()
        c.close()
        os.replace(path, out / "fields.sqlite")
    (out / "pig.json").write_text(json.dumps(manifest, indent=2), encoding="utf8")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("aging_zip", type=Path)
    p.add_argument("icu_skill", type=Path)
    p.add_argument("--dest", type=Path, default=TARGET)
    a = p.parse_args()
    build(a.aging_zip, a.icu_skill, a.dest)
