"""Build a private offline HTML reader beside the protected index, never inside docs/."""

import json, sys, gzip, base64
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from vpass.library.search import BASE, connect, status, SYN


def build():
    if BASE.is_relative_to(ROOT):
        raise ValueError("教材缓存必须在工程外")
    catalog = status()["books"]
    with closing(connect(BASE / "books.sqlite")) as c:
        body = [list(r) for r in c.execute("select doc,page,body,mode from pages order by doc,page")]
    blob = json.dumps([catalog, body, SYN], ensure_ascii=False, separators=(",", ":")).encode()
    data = base64.b64encode(gzip.compress(blob, compresslevel=5, mtime=0)).decode("ascii")
    page = (ROOT / "tools/reader.html").read_text("utf8").replace("##BOOKS##", data)
    (BASE / "检索.html").write_text(page, encoding="utf8")
    print(len(catalog), len(body), len(page))


if __name__ == "__main__":
    build()
