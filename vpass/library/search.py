from collections import Counter
from contextlib import closing
from pathlib import Path
import sqlite3, os, re, json, hashlib, unicodedata

ROOT = Path(__file__).resolve().parents[2]
BASE = Path(os.environ.get("VPASS_LIBRARY", ROOT.parent / "V-PASS_本地知识库")).resolve()
CORE = ("5.医学统计学", "流行病学", "卫生统计学", "刘桂芬", "4.《", "7.中华", "8.系统", "10.实用")
SYN = {
    "or": "比值比",
    "odds ratio": "比值比",
    "rr": "相对危险度",
    "hr": "比例风险",
    "irr": "人时",
    "pr": "患病率比",
    "rd": "归因危险度",
    "cox": "比例风险",
    "confounding": "混杂",
    "bias": "偏倚",
    "cohort": "队列研究",
    "sensitivity": "灵敏度",
    "survival": "生存分析",
    "logistic": "logistic",
    "随机对照试验": "随机对照",
    "优势比": "比值比",
    "相对危险度rr": "相对危险度",
}
FIELDS = {
    "收缩压": "systolic",
    "舒张压": "diastolic",
    "年龄": "age",
    "糖尿病": "diabetes",
    "死亡": "death",
    "住院": "admission",
    "性别": "sex",
    "高血压": "hypertension",
    "心率": "heart rate",
    "吸烟": "smoking",
    "体重": "weight",
    "血糖": "glucose",
    "抑郁": "depression",
    "住院时长": "los",
    "血压": "blood pressure",
}


def connect(p):
    if not p.is_file():
        raise ValueError("本机尚未构建此索引。请核对知识库位置。")
    c = sqlite3.connect(p.as_uri() + "?mode=ro", uri=True)
    c.row_factory = sqlite3.Row
    c.execute("pragma query_only=on")
    return c


def clean(s):
    s = unicodedata.normalize("NFKC", s).lower()
    return re.sub(r"(?<=[一-鿿])\s+(?=[一-鿿])", "", s)


def words(s):
    for token in re.findall(r"[一-鿿]+|[a-z0-9]+", clean(s)):
        if "一" <= token[0] <= "鿿":
            for i in range(len(token) - 1):
                yield token[i : i + 2]
        else:
            yield token


def query(s):
    if not isinstance(s, str) or not 2 <= len(s.strip()) <= 80:
        raise ValueError("请输入 2 至 80 个字符")
    return clean(s.strip())


def search(q, book="", limit=8, base=BASE):
    original = query(q)
    term = SYN.get(original, original)
    tokens = list(dict.fromkeys(words(term)))[:20]
    if not tokens:
        raise ValueError("请提供完整术语")
    size = min(25, max(1, int(limit)))
    with closing(connect(base / "books.sqlite")) as db:
        sql = """select p.doc,p.page,p.mode,p.body,p.title,b.name,b.sha,b.core,rank from ft
        join pages p on p.id=ft.rowid join books b on b.doc=p.doc where ft match ?"""
        args = []
        if book:
            if book == "core":
                sql += " and b.core=1"
            else:
                sql += " and b.doc=?"
                args = [book]
        sql += " order by rank limit 160"
        hits = []
        terms = re.findall("[一-鿿]+|[a-z0-9]+", term)
        for join in (" AND ", " OR "):
            if hits:
                break
            for row in db.execute(sql, [join.join('"' + t + '"' for t in tokens), *args]):
                body = clean(row["body"])
                n = sum(t in body for t in terms)
                hit = next((body.find(t) for t in sorted(terms, key=len, reverse=True) if t in body), -1)
                cov = sum(t in body for t in tokens) / len(tokens)
                if cov < 0.55 or hit < 0 and join == " OR " and cov < 0.75:
                    continue
                if hit < 0:
                    hit = max(0, body.find(tokens[0]))
                score = (
                    n * 3 + cov * 2 + row["core"] + 0.1 * min(10, body.count(terms[0])) - row["rank"] * 0.02
                )
                if len(body) < 140:
                    score -= 1
                if "目录" in body[:25]:
                    score -= 1
                begin = max(0, hit - 65)
                out = {k: row[k] for k in ("doc", "name", "page", "mode", "title", "sha")}
                out.update(
                    snippet=row["body"][begin : begin + 204].strip(), matched=term, exact=n == len(terms)
                )
                hits.append((score, out))
        return [x[1] for x in sorted(hits, key=lambda x: -x[0])[:size]]


def dictionary(q, db="", limit=15, base=BASE):
    text = query(q)
    key = FIELDS.get(text, text)
    size = min(40, max(int(limit), 1))
    with closing(connect(base / "fields.sqlite")) as c:
        where = " and db=?" if db else ""
        args = [db] if db else []
        rows = c.execute(
            "select rowid,* from fields where variable=?" + where + " limit ?", [key, *args, size]
        ).fetchall()
        terms = re.findall("[a-z0-9]+|[一-鿿]+", key)
        if len(rows) < size and terms:
            expr = " AND ".join('"' + t + '"' for t in terms)
            rows += c.execute(
                "select f.rowid,f.* from vocab join fields f on f.rowid=vocab.rowid where vocab match ?"
                + where
                + " limit ?",
                [expr, *args, size * 2],
            ).fetchall()
        if not rows or text != key and len(rows) < size:
            rows += c.execute(
                "select rowid,* from fields where (instr(lower(label),?) or instr(lower(variable),?))"
                + where
                + " limit ?",
                [text, text, *args, size],
            ).fetchall()
        return [
            {k: str(row[k] or "")[:200] for k in ("db", "src", "variable", "label", "kind", "missing")}
            for row in {r["rowid"]: r for r in rows}.values()
        ][:size]


def status(base=BASE):
    out = {"books": [], "sources": []}
    if (base / "books.sqlite").is_file():
        with closing(connect(base / "books.sqlite")) as c:
            out["books"] = [dict(r) for r in c.execute("select * from books order by core desc,name")]
    if (base / "fields.sqlite").is_file():
        with closing(connect(base / "fields.sqlite")) as c:
            out["sources"] = [dict(r) for r in c.execute("select * from sources order by db")]
    return out


def page(doc, pg, base=BASE):
    with closing(connect(base / "books.sqlite")) as c:
        r = c.execute(
            "select p.doc,p.page,p.body,p.mode,b.name,b.sha,b.pages from pages p join books b on b.doc=p.doc where p.doc=? and p.page=?",
            (doc, pg),
        ).fetchone()
    if not r:
        raise ValueError("书目或页码不存在")
    return dict(r)
