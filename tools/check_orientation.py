"""Second pass over sparse pages. Retain only candidates with substantial Chinese text gains."""

from read_books import ROOT, DEFAULT, pdf, norm, save, sha
from pathlib import Path
import json, re, tempfile, subprocess
from collections import Counter


def run(dest, source):
    shelf = json.loads((dest / "shelf.json").read_text("utf8"))
    fixed = []
    for book in shelf:
        if "alias" in book:
            continue
        file = source / book["name"]
        assert sha(file) == book["sha"]
        with pdf.open(file) as doc, tempfile.TemporaryDirectory(dir=dest) as folder:
            tmp = Path(folder)
            rows = []
            for f in (dest / "pages" / book["sha"]).glob("*.json"):
                r = json.loads(f.read_text("utf8"))
                if r["mode"] == "text" or len(r["text"]) >= 140 or "angle" in r:
                    continue
                idx = r["page"]
                pg = doc[idx - 1]
                for angle in (90, 270, 0):
                    z = 1850 / max(pg.rect.height, pg.rect.width)
                    pg.get_pixmap(matrix=pdf.Matrix(z, z).prerotate(angle), colorspace=pdf.csGRAY).save(
                        tmp / f"p{idx}_{angle}.png"
                    )
                rows.append((f, r))
            if not rows:
                continue
            names = [p.stem for p in tmp.glob("*.png")]
            result = subprocess.run(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-NonInteractive",
                    "-File",
                    str(ROOT / "tools/read_scans.ps1"),
                    folder,
                ],
                input="\n".join(names) + "\n",
                text=True,
                capture_output=True,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            assert result.stdout.splitlines() == ["OK"] * len(names)
            for f, r in rows:
                idx = r["page"]

                def score(txt):
                    return len(re.findall("[一-鿿]", txt))

                options = [(norm((tmp / f"p{idx}_{ang}.txt").read_text("utf8")), ang) for ang in (90, 270, 0)]
                txt, ang = max(options, key=lambda a: score(a[0]))
                if score(txt) > max(80, score(r["text"]) * 2):
                    r.update(text=txt, mode="ocr", angle=ang)
                elif not r["text"] and book["sha"].startswith("06e5853d3cff") and idx == 887:
                    r.update(text="附录 D\n药剂学", mode="manual", angle=0)
                else:
                    continue
                fixed.append([book["name"], idx, r["angle"]])
                save(f, r)
            print(book["name"], len(rows), len(fixed), flush=True)
    save(dest / "orientation.json", fixed)


if __name__ == "__main__":
    run(DEFAULT, ROOT.parent / "参考资料")
