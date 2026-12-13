"""Extract the local PDF shelf. No network. Reuses only pages with matching source SHA."""

from pathlib import Path
import hashlib, json, os, re, sys, subprocess, threading, time, queue, tempfile
import pymupdf as pdf
import concurrent.futures as cf
import argparse
from collections import Counter

ROOT = Path(__file__).resolve().parents[1]
DEFAULT = ROOT.parent / "V-PASS_本地知识库"
pdf.TOOLS.mupdf_display_warnings(False)
pdf.TOOLS.mupdf_display_errors(False)


def sha(p):
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def save(p, r):
    t = p.with_suffix(".pending")
    t.write_text(json.dumps(r, ensure_ascii=False), encoding="utf8")
    t.replace(p)


def norm(s):
    s = s.replace("\x00", "").replace("\ufffd", "")
    return re.sub(r"(?<=[\u3400-\u9fff]) +| +(?=[\u3400-\u9fff])", "", s).strip()


def extract(source, dest, workers):
    dest.mkdir(exist_ok=True, parents=True)
    print("Local extraction", workers, flush=True)
    start = time.time()
    library = []
    files = sorted(source.glob("*.pdf"))
    for p in files:
        with pdf.open(p) as d:
            toc = [(level, norm(label), pg) for level, label, pg in d.get_toc() if pg > 0]
            item = dict(name=p.name, sha=sha(p), pages=len(d), toc=toc)
            library.append(item)
    assert library
    for it in library:
        if it["name"].startswith("（已压缩）"):
            primary = next(
                (
                    x
                    for x in library
                    if x["name"] == it["name"][5:] and x["pages"] == it["pages"] and x["toc"] == it["toc"]
                ),
                None,
            )
            if primary:
                it["alias"] = primary["sha"]
    save(dest / "shelf.json", library)
    print(
        "sources",
        len(library),
        "indexed pages",
        sum(x["pages"] for x in library if "alias" not in x),
        flush=True,
    )
    processes = []
    local = threading.local()
    jobs = set()
    with tempfile.TemporaryDirectory(dir=dest) as scratch:
        tmp = Path(scratch).resolve()

        def process(key, out, description):
            if not hasattr(local, "ocr"):
                local.ocr = subprocess.Popen(
                    [
                        "powershell.exe",
                        "-NoProfile",
                        "-NonInteractive",
                        "-File",
                        str(ROOT / "tools" / "read_scans.ps1"),
                        str(tmp),
                    ],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    text=True,
                    encoding="utf8",
                    errors="replace",
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
                processes.append(local.ocr)
            proc = local.ocr
            proc.stdin.write(key + "\n")
            proc.stdin.flush()
            status = proc.stdout.readline().strip()
            if status != "OK":
                raise RuntimeError("OCR " + key + " " + status)
            text = norm((tmp / (key + ".txt")).read_text("utf8"))
            description.update(text=text, mode="ocr" if text else "no_text")
            save(out, description)
            for ext in [".txt", ".png"]:
                (tmp / (key + ext)).unlink()

        try:
            with cf.ThreadPoolExecutor(max_workers=workers) as pool:
                priority = [
                    "流行病学",
                    "5.医学统计学",
                    "卫生统计学",
                    "刘桂芬主编",
                    "8.系统",
                    "10.实用",
                    "4.《",
                    "7.中华",
                ]
                for it in sorted(
                    library,
                    key=lambda r: next((i for i, k in enumerate(priority) if r["name"].startswith(k)), 20),
                ):
                    if "alias" in it:
                        continue
                    folder = dest / "pages" / it["sha"]
                    folder.mkdir(exist_ok=True, parents=True)
                    print("START", it["name"], round(time.time() - start, 1), flush=True)
                    with pdf.open(source / it["name"]) as d:
                        for i, pg in enumerate(d):
                            out = folder / f"{i+1:04d}.json"
                            if out.exists():
                                continue
                            text = norm(pg.get_text(sort=True))
                            row = dict(page=i + 1, source=it["sha"])
                            if len(re.findall("[一-鿿a-zA-Z0-9]", text)) >= 40 and "\x00" not in text:
                                save(out, dict(**row, text=text, mode="text"))
                                continue
                            if len(jobs) >= workers * 3:
                                done, jobs = cf.wait(jobs, return_when=cf.FIRST_COMPLETED)
                                for job in done:
                                    job.result()
                            scale = 1632 / max(pg.rect.width, pg.rect.height)
                            key = it["sha"][:12] + "_" + str(i + 1)
                            img = pg.get_pixmap(
                                matrix=pdf.Matrix(scale, scale), colorspace=pdf.csGRAY, alpha=False
                            )
                            img.save(tmp / (key + ".png"))
                            jobs.add(pool.submit(process, key, out, row))
                        if jobs:
                            for job in cf.as_completed(jobs):
                                job.result()
                            jobs.clear()
                    counts = Counter(json.loads(p.read_text("utf8"))["mode"] for p in folder.glob("*.json"))
                    print("DONE", it["name"], dict(counts), round(time.time() - start, 1), flush=True)
        finally:
            for proc in processes:
                proc.stdin.close()
                proc.wait(timeout=12)
    print("Complete", round(time.time() - start, 1), flush=True)


if __name__ == "__main__":
    args = argparse.ArgumentParser()
    args.add_argument("--source", type=Path, default=ROOT.parent / "参考资料")
    args.add_argument("--dest", type=Path, default=DEFAULT)
    args.add_argument("--workers", type=int, default=6)
    a = args.parse_args()
    extract(a.source, a.dest, max(1, min(10, a.workers)))
