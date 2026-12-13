"""Standalone, print-ready, aggregate-only V-PASS reports.

The calling service owns authentication, protocol binding and approval verification.
Never expose uploaded labels, free-text filters, cached prose, traces or row samples.
"""

from __future__ import annotations

from datetime import datetime
from html import escape
import math
import re

from vpass.stats.semantic_translator import (
    _number,
    _stats,
    _threshold,
    build_clinical_translation,
    report_counts,
)


_AUDIENCES = {
    "policy": ("卫生健康部门", "疫苗监测政策简报", "决策建议"),
    "cdc": ("疾病预防控制机构", "疫苗监测信号复核卡", "核查建议"),
    "technical": ("流行病与统计复核组", "统计分析复核摘要", "复算要点"),
}
_DEMOS = {"ds_yinzhou_benchmark", "ds_hpv_nip_pilot", "ds_center_b_tertiary", "ds_center_c_community"}
_HASH_FIELDS = (("protocol_sha256", "研究协议"), ("data_sha256", "数据快照"), ("result_sha256", "分析结果"))
_CSS = """
*{box-sizing:border-box}body{margin:0;background:#e9eff3;color:#132f43;font:15px/1.65 "Microsoft YaHei","PingFang SC",sans-serif}
main{max-width:920px;margin:24px auto;background:white;border-top:7px solid #07685f;padding:32px 44px;box-shadow:0 12px 40px #16375014}
header,.row,.pair,.meta{display:flex;justify-content:space-between;align-items:center;gap:14px;flex-wrap:wrap}
header{font-size:13px;color:#475e6d;border-bottom:1px solid #c7d6df;padding-bottom:14px}
header b{letter-spacing:.13em;color:#056459;font-size:17px}header strong{padding:4px 10px;background:#fff2da;color:#884312;border-radius:4px}
header strong.ok{color:#03594e;background:#e2f6ee}h1{font-size:30px;line-height:1.35;margin:18px 0 4px}
h2{font-size:17px;margin:0 0 5px}h3{margin:0 0 4px;font-size:14px;color:#056459}
p{margin:0 0 8px}.muted,small{font-size:13px;color:#49616f}
.hero{background:#edf6f5;border-left:4px solid #077268;padding:16px 20px;margin:16px 0}
.hero.warn{border-color:#b45309;background:#fdf4e7}.number{font:600 27px/1.4 "Segoe UI",sans-serif;font-variant-numeric:tabular-nums}
.pair{align-items:flex-start;margin:12px 0}.pair>section{flex:1 1 250px}
.row{align-items:baseline;margin:4px 0}.tag{font-size:13px;font-weight:bold}.notice{border-bottom:1px solid #c7d6df;margin-bottom:12px;padding:0 0 8px}
table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums;font-size:14px;margin:8px 0}
th,td{padding:6px 10px;border-bottom:1px solid #dbe6ec;text-align:right}th:first-child,td:first-child{text-align:left}th{background:#f2f6f8}
figure{margin:6px 0 12px}figure svg{width:100%;display:block}figcaption{font-size:12px;color:#49616f}
footer{margin-top:16px;border-top:1px solid #c7d6df;padding-top:10px;color:#486271;font-size:12px}
.hash{display:grid;grid-template-columns:6em 1fr;align-items:center;gap:5px}
code{font:12px/1.6 Consolas,monospace;overflow-wrap:anywhere}
.meta{margin-bottom:4px}figure,.hero,section,footer,table,tr{break-inside:avoid}
@media(max-width:680px){main{padding:16px;margin:0}body{font-size:14px}h1{font-size:24px}.number{font-size:22px}th,td{padding:5px}code{font-size:11px}}
@page{size:A4;margin:14mm}
@media print{body{background:white;font-size:10pt;line-height:1.48}main{margin:0;padding:10px 0;max-width:none;box-shadow:none}
h1{font-size:19pt}header,.muted,small,table,h3{font-size:9pt}h2{font-size:11pt}.hero{padding:9px 14px;margin:9px 0}
.number{font-size:16pt}figure svg{max-height:72px}.pair{gap:20px;margin:8px 0}footer,figcaption,code{font-size:8pt}
header strong,.hero,th{print-color-adjust:exact}th,td{padding:4px 8px}p{margin-bottom:5px}}
"""


def _date(value: object) -> str:
    if not isinstance(value, str) or not re.fullmatch(
        r"\d{4}-\d\d-\d\d[ T]\d\d:\d\d(?::\d\d(?:\.\d{1,6})?)?(?:Z|[+-]\d\d:\d\d)?", value
    ):
        return ""
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).isoformat(" ", timespec="seconds")
    except ValueError:
        return ""


def _interval_plot(run: dict) -> str:
    """One log-scale point and CI, with enough domain padding for labels."""
    lo, hi = run["primary_ci"]
    estimate = run["primary_effect"]
    left, right = min(math.log(lo), -0.15), max(math.log(hi), 0.15)

    def x(value):
        return 46 + 608 * (math.log(value) - left) / (right - left)

    a, b, point, null = (x(value) for value in (lo, hi, estimate, 1.0))
    return f"""
    <figure><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 700 84" role="img" aria-label="主估计与百分之九十五置信区间">
    <path d="M34 43H666" stroke="#a9c1cb"/>
    <path d="M{null:.2f} 20V65" stroke="#6b7981" stroke-width="1.5" stroke-dasharray="4 3"/>
    <path d="M{a:.2f} 43H{b:.2f}M{a:.2f} 35V51M{b:.2f} 35V51" fill="none" stroke="#07685f" stroke-width="3"/>
    <circle cx="{point:.2f}" cy="43" r="7" fill="#07685f" stroke="white" stroke-width="2"/>
    <g font-size="14" fill="#335568" text-anchor="middle"><text x="{null:.2f}" y="14">1</text>
    <text x="44" y="76">比值较小</text><text x="656" y="76">比值较大</text></g></svg>
    <figcaption>圆点为主估计，横线为 95% 置信区间。横轴取对数，虚线表示比值为 1。</figcaption></figure>"""


def _denominators(counts: dict, metric: str) -> str:
    if metric == "RI":
        return f"""
        <h2>观察窗口与事件</h2>
        <p class="muted">接种队列共 {counts['n_vaccinated_cohort']:,} 人。该人数不代表接种剂次或自身对照病例数。</p>
        <table><thead><tr><th>窗口</th><th>接种后天数</th><th>事件数</th></tr></thead>
        <tbody><tr><td>风险窗</td><td>第 1–7 天</td><td>{counts['window_risk_1_7d_events']:,}</td></tr>
        <tr><td>对照窗</td><td>第 22–63 天</td><td>{counts['window_control_22_63d_events']:,}</td></tr></tbody></table>
        <p class="muted">两个窗口时长不同，事件数不能直接用作发生率比。</p>"""
    return f"""
    <h2>主分析队列</h2>
    <table><thead><tr><th>组别</th><th>纳入人数</th><th>结局事件数</th></tr></thead>
    <tbody><tr><td>接种组</td><td>{counts['n_exposed']:,}</td><td>{counts['events_exposed_masked']:,}</td></tr>
    <tr><td>参照组</td><td>{counts['n_unexposed']:,}</td><td>{counts['events_unexposed_masked']:,}</td></tr></tbody></table>"""


def _design_summary(run: dict) -> str:
    """Use validated protocol constants, never free-text filters or observed dates."""
    filters = run.get("filters") or {}
    parts = []
    for key, label in (("washout_days", "洗脱期"), ("followup_days", "计划随访上限")):
        days = filters.get(key)
        if type(days) is int and 0 <= days <= 3650:
            parts.append(f"{label} {days} 天")
    parts.append("纳入条件见研究协议")
    return "　·　".join(parts)


def _diagnostics(run: dict) -> str:
    if run.get("design_code") == "SCCS":
        return "核查风险窗与对照窗是否完整，尤其关注事件影响后续接种或观察时长的情形。"
    stats = _stats(run)
    smd = _number(run.get("max_smd_post"))
    w_min, w_max = (_number(stats.get("iptw_weight_" + name)) for name in ("min", "max"))
    text = "未提供有效的加权后平衡诊断。"
    if smd is not None and smd >= 0:
        text = f"调整变量加权后最大绝对标准化差异为 {smd:.4g}。"
    if w_min is not None and w_max is not None and 0 < w_min <= w_max:
        text += f"权重范围为 {w_min:.4g} 至 {w_max:.4g}。"
    return text + "另需核查时间变化及未纳入的混杂因素。"


CHAPTERS = """<nav class="chapters" aria-label="报告目录"><a href="#decision">决策简报 ↓</a><a href="#cdc">疾控报告 ↓</a><a href="#technical">统计技术报告 ↓</a></nav>
<h2 id="decision">决策简报</h2>"""
CHAPTER_STYLE = """
.batch-note{border-left:3px solid #28777a;background:#edf6f6;color:#214358;padding:12px;margin:12px 0}.chapters{display:flex;gap:12px;flex-wrap:wrap;margin:24px 0 16px}
.chapters a{padding:8px 14px;border-radius:6px;background:#e8f5f1;color:#03635a;text-decoration:none;font-weight:700}
h2[id]{border-top:2px solid #17556a;padding-top:16px;scroll-margin-top:16px;break-after:avoid}
@media print{.chapters{display:none}#technical{break-before:page}}
"""


def population_label(run):
    """Only controlled values from the normalized design may enter an export name."""
    f = run.get("filters", {})
    tags = []
    for x in f.get("where_rules", []):
        k, v = x.get("var_id"), x.get("value")
        if k == "person.gender_source_value" and v in ("1", "2"):
            tags.append("男性" if v == "1" else "女性")
        if (
            k == "derived.age_years"
            and type(v) in (int, float)
            and 0 <= v <= 120
            and x.get("op") in (">=", "<=")
        ):
            tags.append(f"{v:g}岁" + ("及以上" if x["op"] == ">=" else "及以下"))
    if not tags:
        tags.append("方案人群")
    if run.get("design_code") == "COHORT_TTE":
        tags.append(f'调整{len(f.get("adjustment_covariates", []))}项')
    return " · ".join(tags)


def render_brief(run: dict, audience: str) -> str:
    """Render only whitelisted aggregates. Never trust embedded narrative fields."""
    combined = audience == "combined"
    if combined:
        audience = "technical"
    if audience not in _AUDIENCES:
        raise ValueError("报告受众只支持 policy、cdc 或 technical")
    group, title, action = _AUDIENCES[audience]
    release = run.get("release") or {}
    k = _threshold(run)
    hashes = []
    for key, label in _HASH_FIELDS:
        digest = release.get(key)
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", digest):
            digest = ""
        hashes.append((label, digest))
    reviewed = _date(release.get("reviewed_at"))
    approved = (
        release.get("approved") is True
        and k is not None
        and "k" in release
        and bool(reviewed)
        and all(digest for _, digest in hashes)
    )
    status = "已审核签发" if approved else "内部草稿 · 未签发"
    scope = "仅限批准范围使用" if approved else "仅供域内复核，禁止对外发布"
    demo = release.get("mode") == "demo" or run.get("dataset_id") in _DEMOS or run.get("is_synthetic") is True
    if demo:
        scope = "模拟数据 · 仅供演示，不能用于公共卫生决策"
    trans = build_clinical_translation(run)
    sections = trans["report_sections"]
    # Display only when both primary groups/windows and the numeric checks pass.
    show = trans["reportable"] and not run.get("review_blocks")
    if show:
        metric = trans["metric_name"]
        metric_note = (
            "HR 比较两组仍处于风险集者的瞬时风险，不能直接换算为累计保护率。"
            if metric == "HR"
            else "RI 比较接种后两个时间窗的事件发生率，不能据此认定接种导致事件。"
        )
        result = f"""
        <div class="hero{' warn' if trans['evidence_status'] == 'RISK' else ''}">
        <div class="row"><span class="number">{escape(trans['primary_headline_metric'])}</span>
        <b>{escape(trans['primary_headline_sub'])}</b></div>
        <p>{escape(sections['finding'])}</p><small>{metric_note}</small></div>
        {_interval_plot(run)}
        {_denominators(report_counts(run), metric)}
        <p>{escape(trans['absolute_impact_text'])}</p>"""
        uncertainty = escape(sections["uncertainty"]) + " " + escape(trans["power_clinical_text"])
        if audience == "technical":
            uncertainty += " " + escape(_diagnostics(run))
    else:
        notice = (
            sections["finding"]
            if trans["evidence_status"] in ("LOW_POWER", "INCOMPLETE", "INCONSISTENT")
            else "可披露的主分析计数不足或缺失，已隐藏计数及其派生结果。"
        )
        result = f'<div class="hero warn"><h2>暂缓判读</h2>{escape(notice)}</div>'
        uncertainty = "当前材料不足以判断关联方向，无法据此排除风险或认定保护作用。"
    recommended = (
        sections["next_step"] if show else "在授权环境核实协议、病例定义、统计把握度和结果披露条件。"
    )
    if show and audience == "cdc":
        recommended += " 诊断编码只用于发现线索，病例确认需要单独复核。"
    elif show and audience == "policy":
        recommended += " 评估人群影响前，还需可比的绝对风险估计。"
    warnings = [str(x) for x in release.get("notices", []) if isinstance(x, str)]
    if warnings:
        uncertainty += " " + escape("。".join(warnings)) + "。"
    if audience == "technical" and show:
        uncertainty += " " + (
            "固定窗口未校正年龄与季节变化。"
            if metric == "RI"
            else "参照索引日按接种日期分布分配，未构建逐日风险集。单中心 Cox 模型按个体估计稳健标准误，未传播倾向评分估计误差。"
        )
    provenance = "".join(
        f'<div class="hash"><span>{label}</span><code>{digest or "未提供有效指纹"}</code></div>'
        for label, digest in hashes
    )
    review_note = ("审核时间 " + reviewed) if approved else "尚无完整的签发记录"
    if run.get("method_trace") and approved:
        info = run["reproducibility"]
        sid = run.get("run_id", "")
        if re.fullmatch("[a-f0-9]{32}", sid):
            provenance += f'<div class="hash"><span>运行编号</span><code>{sid}</code></div>'
        safeenv = info.get("software", {})
        details = " · ".join(
            escape(k) + " " + escape(str(safeenv[k]))
            for k in ("python", "numpy", "scipy", "sqlite")
            if k in safeenv
        )
        from vpass import __version__

        provenance += f'<p>V-PASS {__version__} · 种子 {int(info["random_seed"])} · {details}</p>'
    threshold = f"最小披露单元 {k}" if k is not None else "披露阈值待核实"
    from vpass.reporting.trace import trace_html, article

    trace = trace_html(run, audience) if show else ""
    header = f'<header><span><b>V-PASS 3.2</b>　{group}</span><strong class="{"ok" if approved else "draft"}">{status}</strong></header>'
    body = f"""
{result}
<div class="pair"><section><h3>结果的可信度</h3>{uncertainty}</section>
<section><h3>{action}</h3>{escape(sections[audience])} {escape(recommended)}</section></div>
{trace}
<p class="muted">本页仅说明单个疫苗与结局的关联。若来自多项筛查，还需考虑多重检验和独立验证。</p>
<footer><div class="meta"><b>复核索引 · SHA-256</b><span>{threshold}　·　{review_note}</span></div>
{provenance}<small>指纹用于域内回溯。审核状态不代表因果关系成立。　Pandoc HTML5 · LaTeX.css</small></footer>"""
    if combined:
        title = (
            sections["vaccine"]
            + "与"
            + sections["outcome"]
            + ("的自身对照分析报告" if trans["metric_name"] == "RI" else "的队列分析报告")
        )
        title += "（" + population_label(run) + "）"
        footer = body[body.index("<footer>") :]
        if show:
            header = header.replace(group, "综合分析报告")
            body = (
                CHAPTERS
                + result.split("<h2>")[0]
                + f'<p>{escape(sections["policy"])} 评估人群影响前，还需可比的绝对风险估计。</p>'
                + '<h2 id="cdc">疾控报告</h2>'
                + _denominators(report_counts(run), metric).replace("<h2>", "<h3>").replace("</h2>", "</h3>")
                + f'<p>{escape(trans["absolute_impact_text"])}</p><p>{escape(sections["cdc"])} {escape(recommended)}</p>'
                + "<p>诊断编码只用于发现线索，病例确认需要单独复核。</p>"
                + '<h2 id="technical">统计技术报告</h2>'
                + f'<p>{escape(sections["technical"])}</p><p>{uncertainty}</p>'
                + trace
                + '<p class="muted">若来自多项筛查，还需考虑多重检验和独立验证。</p>'
                + footer
            )
    family = release.get("multiplicity")
    if combined and show and approved and family:
        adjusted = float(family["adjusted"])
        prefix = escape(str(family["id"])[:8])
        text = (
            f'<p class="batch-note"><b>探索性交叉分析 · 批次 {prefix}</b>　'
            f'预设 {int(family["size"])} 项主检验，其中 {int(family["valid"])} 项可估计。'
            f"本项 Holm 校正 P 值为 {adjusted:.5g}。图中为单项 95% 置信区间，原始 P 值未经校正。"
            "未能估计的组合保留在计划检验总数中。请结合研究设计独立验证。</p>"
        )
        body = body.replace('<h2 id="decision">决策简报</h2>', '<h2 id="decision">决策简报</h2>' + text, 1)
    return article(
        title,
        (
            ("签发编号 " + run.get("run_id", "")[:8] if approved else "内部复核")
            if combined
            else sections["vaccine"] + "与" + sections["outcome"]
        ),
        scope,
        header,
        trans["design_plain_zh"] + "　·　" + _design_summary(run),
        body,
        _CSS + CHAPTER_STYLE if combined else _CSS,
    )
