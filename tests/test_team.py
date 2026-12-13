"""Only synthetic fixtures, storage outside the checkout."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from team.store import Drive, DriveError, cards, card_text
from team.library import Library
from team.site import transfer_url, development_folder
from vpass.library.search import dictionary, search, status


class TeamTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        for name in ("share", "cache", "catalog", "project"):
            (self.base / name).mkdir()
        self.drive = Drive(self.base / "share", True)
        self.lib = Library(self.drive, self.base / "cache")

    def text(self, text, name="record.md"):
        path = self.base / name
        path.write_text(text, "utf8")
        return path

    def test_update_collision_history_and_changed_bytes(self):
        d = self.drive
        first = d.publish("KB-0001", "模拟甲", self.text("测试初版"), 0)
        second = d.publish("KB-0001", "模拟乙", self.text("研究设计修订"), 1)
        with self.assertRaises(DriveError):
            d.publish("KB-0001", "其他人", self.text("模拟冲突"), 1)
        self.assertEqual(d.latest(), [second])
        self.assertEqual(d.revisions(first.id), [2, 1])
        d.verify(first)
        d.content(second).write_bytes(b"changed")
        with self.assertRaises(DriveError):
            d.verify(second)

    def test_catalog_contains_no_private_fields(self):
        r = self.drive.publish("KB-0022", "内部标题", self.text("内部方法内容"), 0)
        folder = self.base / "catalog"
        path = r.export(folder)
        self.assertEqual(cards(folder)[r.id], {"id": "KB-0022", "revision": 1, "format": "md"})
        self.assertNotIn("内部", path.read_text("utf8"))
        self.assertNotIn(r.sha256, path.read_text("utf8"))
        for extra in (dict(path="x"), dict(revision=True), dict(id="../0001"), dict(format="html")):
            with self.assertRaises(DriveError):
                card_text({**r.card, **extra})
        path.write_text(json.dumps({**r.card, "secret": "blocked"}), "utf8")
        with self.assertRaises(DriveError):
            cards(folder)

    def test_storage_guard(self):
        for code in ("../BK-0001", "DS-0055/..", "KB-1", "kb-1111", "KB-0001:alt"):
            with self.assertRaises(DriveError):
                self.drive.path(code)
        with self.assertRaises(DriveError):
            Drive(self.base / "share", True)
        with self.assertRaises(DriveError):
            development_folder(self.drive.root, self.drive)
        with self.assertRaises(DriveError):
            development_folder(self.base, self.drive)
        self.text("research", "project/mode")
        with self.assertRaises(DriveError):
            development_folder(self.base / "project", self.drive)
        try:
            (self.drive.root / "knowledge").symlink_to(self.base / "project", target_is_directory=True)
        except OSError:
            return
        with self.assertRaises(DriveError):
            self.drive.path("KB-0001")

    def test_library_updates_separate_from_data_and_base(self):
        d = self.drive
        d.publish("DS-0001", "模拟数据", self.text("x,y\n禁止索引,55", "fake.csv"), 0)
        d.publish(
            "DD-0001",
            "模拟字典",
            self.text("variable,label,kind,missing\npilot,试验变量,int,99", "dict.csv"),
            0,
        )
        d.publish("KB-0001", "旧版", self.text("原始问题"), 0)
        self.lib.refresh()
        self.assertEqual(search("禁止索引", base=self.lib.cache), [])
        self.assertEqual(dictionary("pilot", base=self.lib.cache)[0]["label"], "试验变量")
        self.assertTrue(search("原始问题", base=self.lib.cache))
        rec = d.publish("KB-0001", "新版", self.text("混杂因素"), 1)
        self.lib.refresh("KB")
        self.assertEqual(search("原始问题", base=self.lib.cache), [])
        self.assertEqual(search("混杂因素", base=self.lib.cache)[0]["sha"], rec.sha256)
        self.assertEqual(search("混杂因素", "core", base=self.lib.cache), [])
        other = Library(d, self.base / "project", self.lib.cache)
        other.refresh("BK")
        self.assertEqual(len(status(other.cache)["books"]), 1)
        d.content(rec).write_bytes(b"changed")
        with self.assertRaises(DriveError):
            self.lib.refresh()
        self.assertTrue(search("混杂因素", base=self.lib.cache))

    def test_text_pdf_and_image_only_failure(self):
        try:
            from pypdf import PdfWriter
            from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
        except ImportError:
            self.skipTest("Install requirements-team.txt for PDF support")
        file = self.base / "synthetic.pdf"
        pdf = PdfWriter()
        page = pdf.add_blank_page(240, 200)
        pdf.write(file)
        with self.assertRaises(DriveError):
            self.drive.publish("BK-0001", "空白页", file, 0)
        font = DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }
        )
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
        )
        stream = DecodedStreamObject()
        stream.set_data(b"BT /F1 12 Tf 22 80 Td (synthetic methods) Tj ET")
        page[NameObject("/Contents")] = pdf._add_object(stream)
        pdf.write(file)
        rec = self.drive.publish("BK-0001", "模拟教材", file, 0)
        self.lib.refresh()
        hit = search("synthetic", base=self.lib.cache)[0]
        self.assertEqual((hit["page"], hit["sha"]), (1, rec.sha256))

    def test_no_unreadable_notes(self):
        for code, name, text in [
            ("DD-0001", "bad.csv", "x,y\n1,2"),
            ("KB-0002", "bad.md", " "),
            ("KB-0003", "bad.py", "malformed"),
        ]:
            with self.assertRaises(DriveError):
                self.drive.publish(code, "模拟", self.text(text, name), 0)
        self.assertEqual(self.drive.latest(), [])

    def test_google_drive_folder_link_only(self):
        url = "https://drive.google.com/drive/u/0/folders/EXAMPLE12345"
        self.assertEqual(transfer_url(url), url)
        for val in (url.replace("folders", "project"), url + "?name=x", "https://example.org", url + "/../"):
            with self.assertRaises(DriveError):
                transfer_url(val)

    def test_account_and_research_flow(self):
        subprocess.run([sys.executable, "-B", "-m", "tests.team_flow"], check=True, timeout=120)
