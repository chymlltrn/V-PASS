"""Reconstruct the two adapted report assets and compare to the runtime copies."""

import hashlib
import json
import re
import subprocess
from pathlib import Path

root = Path(__file__).resolve().parents[1]
assets = root / "vpass/reporting/assets"
third = root / "third_party"
latex = third / "LaTeX.css"
template = third / "Pandoc/default.html5"
receipt = json.loads((root / "validation/templates.json").read_text("utf8"))
for item, path in zip(receipt, [template, latex / "style.css"]):
    assert hashlib.sha256(path.read_bytes()).hexdigest() == item["sha256"]
assert (latex / "LICENSE").read_bytes() == (assets / "LICENSE-LaTeX.css.txt").read_bytes()
css = re.sub(r"@font-face\s*\{[^{}]*\}", "", (latex / "style.css").read_text("utf8"))
css = "/*\n" + (latex / "LICENSE").read_text("utf8") + "\n*/\n" + css
assert css.strip() == (assets / "academic.css").read_text("utf8").strip()
assert not re.search(r"@import|url\s*\(", css)
version = subprocess.check_output(["pandoc", "-v"], encoding="utf8").splitlines()[0]
assert version.split()[-1] == "3.1.11.1", version
cmd = ["pandoc", "-f", "markdown", "-t", "html5", "-s", "--template", str(template), "--wrap=none"]
for metadata in (
    "lang=zh-CN",
    "title=VPASSTITLE",
    "subtitle=VPASSSUBTITLE",
    "abstract=VPASSABSTRACT",
    "author=VPASSAUTHOR",
):
    cmd.extend(["-M", metadata])
page = subprocess.run(cmd, input="VPASSBODY\n", capture_output=True, check=True, encoding="utf8").stdout
csp = """<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"><style>VPASSSTYLE</style>"""
page = re.sub("<style>.*?</style>", csp, page, count=1, flags=re.S)
page = re.sub(r'(<div class="abstract-title">)[^<]*(</div>)', r"\1研究概览\2", page)
page = (
    page.replace("<body>", "<body><main>VPASSHEAD")
    .replace("<p>VPASSBODY</p>", "<article>VPASSBODY</article>")
    .replace("</body>", "</main></body>")
)
assert page.strip() == (assets / "article.html").read_text("utf8").strip()
print(version, "and LaTeX.css converted assets match")
