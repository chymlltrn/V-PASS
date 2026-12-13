"""
V-PASS Pro v2.0 知识与术语 SQLite 数据库引擎 (`vpass_knowledge.db`)
统一承载：
1. `pubmed_literature` (18+ 篇真实 PubMed 权威文献，支持离线全文/MeSH/BM25+TF-IDF 混合检索 + BibTeX 导入导出 + 可选 NCBI E-utilities 同步)
2. `stat_textbooks` (8 章经典生物统计学与因果推断专著公式推导库)
3. `medical_terminology` (医学常用术语临床解读、禁用俗称与流行病学使用规范词典)
"""
import json
import math
import re
import sqlite3
from collections import Counter
from pathlib import Path
from typing import List, Dict, Optional

from vpass.kb.pubmed_and_books_seed import PUBMED_SEED_RECORDS, TEXTBOOK_CHAPTERS_SEED
from vpass.kb.terminology_seed import MEDICAL_TERMINOLOGY_SEED


def _tokenize(text: str) -> List[str]:
    en = [m.lower() for m in re.findall(r"[a-zA-Z0-9_\-\.]+", text)]
    zh_segs = re.findall(r"[\u4e00-\u9fff]+", text)
    zh_bi = []
    for seg in zh_segs:
        if len(seg) == 1:
            zh_bi.append(seg)
        else:
            for i in range(len(seg) - 1):
                zh_bi.append(seg[i : i + 2])
    return en + zh_bi


class KnowledgeDatabase:
    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        if not self.db_path.exists():
            self.initialize_seed_db()

    def initialize_seed_db(self) -> dict:
        conn = sqlite3.connect(str(self.db_path))
        cur = conn.cursor()
        cur.executescript(
            """
            DROP TABLE IF EXISTS pubmed_literature;
            DROP TABLE IF EXISTS stat_textbooks;
            DROP TABLE IF EXISTS medical_terminology;

            CREATE TABLE pubmed_literature (
                doc_id TEXT PRIMARY KEY,
                pmid TEXT,
                pmcid TEXT,
                doi TEXT,
                title TEXT,
                authors TEXT,
                journal TEXT,
                year INTEGER,
                topic_category TEXT,
                mesh_terms TEXT,
                key_effect_metric TEXT,
                abstract_zh TEXT,
                url TEXT
            );

            CREATE TABLE stat_textbooks (
                book_id TEXT PRIMARY KEY,
                book_title TEXT,
                authors_year TEXT,
                chapter TEXT,
                method_tag TEXT,
                formula_display TEXT,
                formula_latex TEXT,
                assumptions TEXT,
                pitfalls TEXT
            );

            CREATE TABLE medical_terminology (
                term_id TEXT PRIMARY KEY,
                domain TEXT,
                code TEXT,
                name_zh TEXT,
                name_en TEXT,
                forbidden_variants TEXT,
                clinical_interpretation TEXT,
                epi_usage TEXT
            );
            """
        )

        for r in PUBMED_SEED_RECORDS:
            cur.execute(
                "INSERT INTO pubmed_literature VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    r["doc_id"], r["pmid"], r["pmcid"], r["doi"], r["title"], r["authors"],
                    r["journal"], r["year"], r["topic_category"], r["mesh_terms"],
                    r["key_effect_metric"], r["abstract_zh"], r["url"],
                ),
            )

        for b in TEXTBOOK_CHAPTERS_SEED:
            cur.execute(
                "INSERT INTO stat_textbooks VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    b["book_id"], b["book_title"], b["authors_year"], b["chapter"],
                    b["method_tag"], b["formula_display"], b["formula_latex"],
                    b["assumptions"], b["pitfalls"],
                ),
            )

        for t in MEDICAL_TERMINOLOGY_SEED:
            cur.execute(
                "INSERT INTO medical_terminology VALUES (?,?,?,?,?,?,?,?)",
                (
                    t["term_id"], t["domain"], t["code"], t["name_zh"], t["name_en"],
                    t["forbidden_variants"], t["clinical_interpretation"], t["epi_usage"],
                ),
            )

        conn.commit()
        counts = {
            "pubmed_literature": cur.execute("SELECT COUNT(*) FROM pubmed_literature").fetchone()[0],
            "stat_textbooks": cur.execute("SELECT COUNT(*) FROM stat_textbooks").fetchone()[0],
            "medical_terminology": cur.execute("SELECT COUNT(*) FROM medical_terminology").fetchone()[0],
        }
        conn.close()
        return counts

    def get_all_pubmed(self) -> List[dict]:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        rows = [dict(r) for r in conn.execute("SELECT * FROM pubmed_literature ORDER BY year DESC").fetchall()]
        conn.close()
        return rows

    def get_all_textbooks(self) -> List[dict]:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        rows = [dict(r) for r in conn.execute("SELECT * FROM stat_textbooks").fetchall()]
        conn.close()
        return rows

    def get_all_terminology(self, domain: Optional[str] = None, query: Optional[str] = None) -> List[dict]:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        sql = "SELECT * FROM medical_terminology"
        params = []
        if domain and domain != "ALL":
            sql += " WHERE domain = ?"
            params.append(domain)
        rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
        conn.close()
        if query and query.strip():
            q = query.strip().lower()
            rows = [
                r for r in rows
                if any(q in str(r[k]).lower() for k in ("code", "name_zh", "name_en", "forbidden_variants", "clinical_interpretation", "epi_usage"))
            ]
        return rows

    def hybrid_search_rag(self, query: str, top_k: int = 5) -> List[dict]:
        """对 PubMed 文献库与生物统计专著库联合执行 BM25 稀疏 + TF-IDF 余弦混合检索"""
        docs = []
        for p in self.get_all_pubmed():
            docs.append({
                "id": p["doc_id"],
                "kind": "PUBMED",
                "title": p["title"],
                "citation": f"{p['authors']} ({p['year']}). {p['journal']}. {p['doc_id']} doi:{p['doi']}",
                "highlight": p["key_effect_metric"],
                "detail": p["abstract_zh"],
                "url": p["url"],
                "raw_text": f"{p['doc_id']} {p['title']} {p['topic_category']} {p['mesh_terms']} {p['key_effect_metric']} {p['abstract_zh']}",
            })
        for b in self.get_all_textbooks():
            docs.append({
                "id": b["book_id"],
                "kind": "TEXTBOOK",
                "title": f"{b['book_title']} — {b['chapter']}",
                "citation": f"{b['authors_year']} [{b['method_tag']}]",
                "highlight": b["formula_display"],
                "detail": f"前提假设：{b['assumptions']} ｜ 偏倚警示：{b['pitfalls']}",
                "url": "",
                "raw_text": f"{b['book_id']} {b['book_title']} {b['chapter']} {b['method_tag']} {b['formula_display']} {b['assumptions']} {b['pitfalls']}",
            })

        doc_toks = [_tokenize(d["raw_text"]) for d in docs]
        N = len(docs)
        avgdl = sum(len(t) for t in doc_toks) / max(N, 1)
        df = Counter()
        for t in doc_toks:
            for w in set(t):
                df[w] += 1

        q_toks = _tokenize(query)
        q_cnt = Counter(q_toks)
        scored = []
        for idx, d in enumerate(docs):
            dt = doc_toks[idx]
            dc = Counter(dt)
            dl = len(dt)
            bm25 = 0.0
            for w in set(q_toks):
                if w in dc:
                    idf = math.log(1.0 + (N - df[w] + 0.5) / (df[w] + 0.5))
                    bm25 += idf * (dc[w] * 2.5) / (dc[w] + 1.5 * (0.25 + 0.75 * dl / avgdl))
            dot = sum(
                q_cnt[w] * dc[w] * (math.log(1.0 + N / (1.0 + df[w])) ** 2)
                for w in (set(q_cnt) & set(dc))
            )
            qn = math.sqrt(sum((q_cnt[w] * math.log(1.0 + N / (1.0 + df.get(w, 0)))) ** 2 for w in q_cnt))
            dn = math.sqrt(sum((dc[w] * math.log(1.0 + N / (1.0 + df.get(w, 0)))) ** 2 for w in dc))
            cos = dot / (qn * dn + 1e-9)
            scored.append((0.6 * bm25 + 3.2 * cos, d))

        scored.sort(key=lambda x: x[0], reverse=True)
        out = []
        for sc, d in scored[:top_k]:
            item = {k: v for k, v in d.items() if k != "raw_text"}
            item["score"] = round(sc, 3)
            out.append(item)
        return out
