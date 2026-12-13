"""Verify the shipped files before making changes or regenerating samples."""
import hashlib
from pathlib import Path

root = Path(__file__).resolve().parents[1]
items = (root / "SHA256SUMS.txt").read_text("utf8").splitlines()
for row in items:
    expected, name = row.split("  ", 1)
    p = (root / name).resolve()
    if not p.is_relative_to(root) or not p.is_file():
        raise SystemExit("Missing or invalid path: " + name)
    if hashlib.sha256(p.read_bytes()).hexdigest() != expected:
        raise SystemExit("Content differs: " + name)
print("Verified", len(items), "package files")
