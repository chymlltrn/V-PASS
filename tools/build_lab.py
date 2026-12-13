"""Build public synthetic pages and separate private reader link. No textbook snippets are exported."""

from pathlib import Path
import base64
import sys, tempfile, re, json, hashlib, shutil
from html import escape

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from vpass.agent.workflow import Lab
from vpass.workflow.overview import method_row
from vpass.agent.plan import ROUTES, FORMATS, env
from vpass.agent.report import report
from vpass.workflow.service import StudyService, canonical
from vpass.library.search import status, BASE


def build():
    lines = []
    results = []
    target = ROOT / "examples/methods"
    target.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=ROOT) as td:
        lab = Lab(StudyService(td))
        for i, d in enumerate(ROUTES):
            info = lab.add("analyst", None, FORMATS[i % len(FORMATS)], d)
            j = lab.propose("analyst", info["sha"], info["fmt"], info["spec"])
            for role, k in [("reviewer", "plan_hash"), ("signer", "result_hash")]:
                j = lab.gate(role, j["id"], j["stage"], j[k])
            run = lab.verified(j["id"])
            assert run["demo"]
            p = run["plan"]
            r = run["result"]
            rule = p["rule"]
            summary = dict(
                key=d,
                overview=method_row(run),
                format=p["format"],
                reviewed=True,
                plan_hash=j["plan_hash"],
                result_hash=j["result_hash"],
                result=r,
            )
            results.append(summary)
            print(d, p["format"], r["estimate"], flush=True)
            (target / (d + ".json")).write_text(canonical(summary), encoding="utf8")
            page = report(run)
            assert "合成数据" in page and "VPASSBODY" not in page
            (target / (d + "_report.html")).write_bytes(page.encode())
            title = escape(re.search(r"<title>(.*?)</title>", page).group(1))

            def link_for(text, media, name, label):
                payload = base64.b64encode(text.encode()).decode()
                return f'<a class="btn" target="_blank" download="{name}" href="data:{media};base64,{payload}">{label}</a>'

            link = (
                '<div class="chips tools">'
                + link_for(page, "text/html", title + "_" + j["id"][:8] + ".html", "下载综合报告 ↓")
                + link_for(canonical(summary), "application/json", d + ".json", "结果 JSON ↓")
                + "</div>"
            )
            lines.append(
                f'<section id="{j["id"]}"><div class="row"><span class="k">{i+1:02d}　 /　{p["format"].upper()}</span><span class="tag">复算一致</span></div><h2>{escape(rule["label"])}</h2><div class="metric"><b>{r["metric"]}　{r["estimate"]:.4g}</b>95% CI　{r["ci"][0]:.4g} – {r["ci"][1]:.4g}</div><p>{rule["method"]}</p><p class="dim">{rule["check"]}</p>{link}</section>'
            )
    template = (ROOT / "vpass/server/static/lab.html").read_text("utf8")
    style = template.split("<style>")[1].split("</style>")[0]
    catalog = status()
    withdata = (BASE / "coverage.json").exists()
    n = sum(b["pages"] for b in catalog["books"])
    total = sum(b["n"] for b in catalog["sources"])
    head = (
        """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="Content-Security-Policy" content="default-src 'none';style-src 'unsafe-inline';base-uri 'none'"><title>V-PASS 3.2 · 研究方法库</title><style>"""
        + style
        + """.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(330px,100%),1fr));gap:14px}.cards section{margin:0;display:flex;flex-direction:column}.cards .tools{margin-top:auto}.cards h2{margin-top:12px}.intro{background:#e3f3f0;padding:22px;margin:18px 0;border-radius:14px}</style></head><body><header><div class="top"><b class="brand">V-PASS　/　方法库</b><a href="dashboard.html">结果总控台</a><a href="index.html">← 疫苗分析</a></div></header><main><div class="k">V-PASS 3.2　 /　已验证的合成案例</div><h1>按研究设计选择效应量</h1>"""
    )
    body = f"""<div class="intro"><h2>本地知识库　·　{n:,} 个教材页位　 /　{total:,} 条字典记录</h2><p>此页展示本次合成数据演练。要查十库字典、选择字段或发起新的统计分析，请双击工程内的 start_v3.cmd，再打开“方法工作台”。项目研究模式使用单独的角色凭据。</p><div class="tools"><a class="btn on" href="../V-PASS_本地知识库/检索.html">本机教材全文检索 ↗</a><a class="btn" href="V3_使用与验收.md">使用与验收</a></div><small>全文检索仅在配有同级私有知识库的本机可用。原书和字典均不随软件压缩包分发。</small></div>"""
    content = (
        '<p class="dim">九种设计 · 六种文件格式 · 全部为合成数据，不能据此判断现实中的疗效或安全性。</p><div class="cards">'
        + "".join(lines)
        + "</div></main></body></html>"
    )
    (ROOT / "lab.html").write_text(head + body + content, encoding="utf8")
    public = head + "<p>纯静态案例。新建研究须在本机运行完整工程。</p>" + content
    (ROOT / "docs/lab.html").write_text(public, encoding="utf8")
    pubdir = ROOT / "docs/examples/methods"
    pubdir.mkdir(parents=True, exist_ok=True)
    for d in ROUTES:
        for suffix in [".json", "_report.html"]:
            shutil.copyfile(target / (d + suffix), pubdir / (d + suffix))
    public_manifest = {
        p.relative_to(ROOT / "docs").as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in (ROOT / "docs").rglob("*")
        if p.is_file() and p.suffix in (".json", ".html")
    }
    (ROOT / "validation/public.json").write_text(json.dumps(public_manifest, indent=2), encoding="utf8")
    (ROOT / "validation/methods.json").write_text(
        json.dumps(dict(environment=env(), synthetic=True, verified=results), ensure_ascii=False, indent=2),
        encoding="utf8",
    )


if __name__ == "__main__":
    build()
