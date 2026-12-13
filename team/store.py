"""File-based releases. The institution controls access to the selected directory."""

from dataclasses import dataclass, asdict
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CATALOG = ROOT / "catalog"
KINDS = {
    "BK": ("教材", "books", ("pdf",)),
    "KB": ("私有知识", "knowledge", ("md", "txt", "pdf")),
    "DD": ("字段字典", "dictionaries", ("csv",)),
    "DS": ("研究数据", "datasets", ("csv", "tsv", "xlsx", "parquet", "dta", "jsonl")),
}
MAX_INPUT = 96 * 1024**2
MAX_DOC = 256 * 1024**2
MARKER = ".vpass-share-v1"
ID = re.compile(r"(BK|KB|DD|DS)-[0-9]{4,8}")
VERSION = re.compile(r"v([0-9]{6})")


class DriveError(ValueError):
    pass


def kind(code):
    if not isinstance(code, str) or not ID.fullmatch(code):
        raise DriveError("请输入资料编号，例如 KB-0001。")
    return code[:2]


def check_card(card):
    if not isinstance(card, dict) or set(card) != {"id", "revision", "format"}:
        raise DriveError("目录只允许编号、版次和格式。")
    n = card["revision"]
    if type(n) is not int or not 1 <= n <= 999999 or card["format"] not in KINDS[kind(card["id"])][2]:
        raise DriveError("目录中的版次或格式无效。")
    return card


def card_text(card):
    return json.dumps(check_card(card), sort_keys=True, indent=2) + "\n"


def cards(folder=CATALOG):
    result = {}
    for path in folder.iterdir():
        if path.name == "README.md":
            continue
        if path.suffix != ".json" or not path.is_file() or linked(path) or path.stat().st_size > 256:
            raise DriveError("目录内出现非标准条目。")
        text = path.read_text("utf8")
        card = check_card(json.loads(text))
        if path.stem != card["id"] or card_text(card) != text:
            raise DriveError("请用团队资料管理器生成标准目录条目。")
        result[path.stem] = card
    return result


def linked(path):
    return (
        path.is_symlink()
        or (hasattr(path, "is_junction") and path.is_junction())
        or (
            path.exists()
            and getattr(path.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        )
    )


def outside(path):
    p = Path(path).expanduser().resolve(strict=True)
    if (
        not p.is_dir()
        or p.is_relative_to(ROOT)
        or ROOT.is_relative_to(p)
        or any((d / ".git").exists() for d in (p, *p.parents))
    ):
        raise DriveError("请选择 Git 仓库之外的独立专用目录。")
    return p


def ensure_safe(root, *parts):
    p = root
    for part in parts:
        p = p / part
        if linked(p):
            raise DriveError("共享目录中不允许链接或重定向。")
    if not p.resolve().is_relative_to(root):
        raise DriveError("路径超出共享目录。")
    return p


def read_small(path):
    with path.open("rb") as f:
        raw = f.read(2049)
    if len(raw) > 2048:
        raise DriveError("版本说明过大。")
    return raw


def stream(source, target=None, limit=None):
    h = hashlib.sha256()
    size = 0
    while block := source.read(1024**2):
        size += len(block)
        if limit and size > limit:
            raise DriveError("文件超过允许的大小。")
        h.update(block)
        if target is not None:
            target.write(block)
    if not size:
        raise DriveError("不能发布空文件。")
    return h.hexdigest(), size


@dataclass(frozen=True)
class Release:
    id: str
    revision: int
    format: str
    title: str
    sha256: str
    size: int
    utc: str

    @property
    def card(self):
        return {"id": self.id, "revision": self.revision, "format": self.format}

    def validate(self):
        check_card(self.card)
        if (
            not isinstance(self.title, str)
            or not 1 <= len(self.title) <= 60
            or not self.title.isprintable()
            or not self.title.strip()
            or type(self.size) is not int
            or self.size < 1
            or not re.fullmatch("[a-f0-9]{64}", self.sha256)
        ):
            raise DriveError("资料标题或版本说明无效。")
        datetime.strptime(self.utc, "%Y-%m-%dT%H:%M:%SZ")
        return self

    def export(self, folder):
        # Reconstruct only the exact enumerated fields, never serialize a private manifest here.
        text = card_text(self.card)
        if linked(folder):
            raise DriveError("目录不能是链接。")
        dest = ensure_safe(folder, self.id + ".json")
        if dest.exists():
            old = check_card(json.loads(read_small(dest)))
            if old["id"] != self.id or old["revision"] > self.revision:
                raise DriveError("现有 Git 目录版本不匹配，停止更新。")
        with tempfile.NamedTemporaryFile("w", encoding="ascii", newline="\n", dir=folder, delete=False) as f:
            f.write(text)
        try:
            os.replace(f.name, dest)
        finally:
            Path(f.name).unlink(missing_ok=True)
        return dest


class Drive:
    def __init__(self, root, initialize=False):
        self.root = outside(root)
        marker = ensure_safe(self.root, MARKER)
        if initialize:
            if any(self.root.iterdir()):
                raise DriveError("初始化须选择新建的空目录，不会改动已有资料。")
            marker.write_bytes(b"V-PASS team 1\n")
        if not marker.is_file() or read_small(marker) != b"V-PASS team 1\n":
            raise DriveError("此处尚未初始化。请确认机构共享盘的专用目录。")

    def path(self, code, revision=None, name=None):
        parts = [KINDS[kind(code)][1], code]
        if revision is not None:
            if type(revision) is not int or not 1 <= revision <= 999999:
                raise DriveError("无效的资料版次。")
            parts.append(f"v{revision:06}")
        if name:
            if name not in ("record.json", *("content." + fmt for fmt in KINDS[kind(code)][2])):
                raise DriveError("资料格式无效。")
            parts.append(name)
        return ensure_safe(self.root, *parts)

    def revisions(self, code):
        folder = self.path(code)
        if not folder.exists():
            return []
        return sorted(
            (int(m[1]) for item in folder.iterdir() if (m := VERSION.fullmatch(item.name))), reverse=True
        )

    def get(self, code, revision):
        try:
            rec = Release(**json.loads(read_small(self.path(code, revision, "record.json")))).validate()
            if rec.id != code or rec.revision != revision:
                raise DriveError("版本编号与目录不符。")
            return rec
        except (TypeError, ValueError, KeyError) as exc:
            raise DriveError("共享盘版本说明无法通过校验。") from exc

    def latest(self):
        rows = []
        for prefix, (_, name, _) in KINDS.items():
            folder = ensure_safe(self.root, name)
            if not folder.exists():
                continue
            for item in sorted(folder.iterdir()):
                if ID.fullmatch(item.name) and item.name.startswith(prefix):
                    versions = self.revisions(item.name)
                    if versions:
                        rows.append(self.get(item.name, versions[0]))
        return rows

    def content(self, rec):
        return self.path(rec.id, rec.revision, "content." + rec.format)

    def verify(self, rec, target=None, limit=None):
        if rec.size > (limit or rec.size):
            raise DriveError("超出导入上限。请在机构内投影必要字段后另行发布。")
        with self.content(rec).open("rb") as src:
            if stream(src, target, limit) != (rec.sha256, rec.size):
                raise DriveError("内容与登记指纹不一致，已停止读取。")

    def publish(self, code, title, source, expected, expected_hash=None):
        from .library import preflight

        source = Path(source)
        fmt = source.suffix[1:].lower()
        check_card(dict(id=code, revision=expected + 1, format=fmt))
        if not source.is_file() or linked(source):
            raise DriveError("请选择普通文件。")
        folder = self.path(code)
        folder.mkdir(parents=True, exist_ok=True)
        versions = self.revisions(code)
        if (versions[0] if versions else 0) != expected:
            raise DriveError("已有其他人更新，请刷新并核对版本。")
        dest = self.path(code, expected + 1)
        # A private staging directory on the same share. Only a complete release is renamed.
        with tempfile.TemporaryDirectory(dir=folder, prefix=".publishing-") as tmp:
            content = Path(tmp) / ("content." + fmt)
            before = source.stat()
            with source.open("rb") as src, content.open("xb") as out:
                sha, size = stream(src, out, None if kind(code) == "DS" else MAX_DOC)
                out.flush()
                os.fsync(out.fileno())
            if expected_hash and sha != expected_hash:
                raise DriveError("收到的内容在发布前发生了变化，已停止发布。")
            after = source.stat()
            if (size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns) or before.st_size != size:
                raise DriveError("源文件正在修改，请保存后重试。")
            rec = Release(
                code,
                expected + 1,
                fmt,
                title.strip(),
                sha,
                size,
                datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            ).validate()
            if expected and self.get(code, expected).sha256 == sha:
                raise DriveError("文件内容与上一版完全一致。")
            preflight(rec, content)
            (Path(tmp) / "record.json").write_text(json.dumps(asdict(rec), ensure_ascii=False), "utf8")
            try:
                Path(tmp).rename(dest)
            except OSError as exc:
                if dest.exists():
                    raise DriveError("已有其他人发布该版，请刷新后核对。") from exc
                raise
        return rec
