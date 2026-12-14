import csv, tempfile, unittest
from pathlib import Path
from tools.blind_review import prepare, score, HEADER


class BlindPanel(unittest.TestCase):
    def test_requires_complete_independent_labels_and_resolution(self):
        def fake(path, who, conflict=False):
            with path.open(encoding="utf-8-sig", newline="") as fp:
                rows = list(csv.DictReader(fp))
            with path.open("w", encoding="utf-8-sig", newline="") as fp:
                w = csv.DictWriter(fp, fieldnames=HEADER)
                w.writeheader()
                for k, row in enumerate(rows):
                    row.update(reviewer_code=who, label="A" if conflict and k == 1 else "D")
                    w.writerow(row)

        with tempfile.TemporaryDirectory() as d:
            path = Path(d)
            prepare(path)
            with self.assertRaises(ValueError):
                score(path)
            fake(path / "r1.csv", "one")
            fake(path / "r2.csv", "one")
            with self.assertRaises(ValueError):
                score(path)
            fake(path / "r2.csv", "two", True)
            self.assertEqual(score(path)["status"], "awaiting_adjudication")
            fake(path / "adjudicate.csv", "two")
            with self.assertRaises(ValueError):
                score(path)
            fake(path / "adjudicate.csv", "three")
            r = score(path)
            self.assertEqual((r["status"], r["disagreements"], r["n"]), ("complete", 1, 448))
