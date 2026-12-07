"""Measured vendor budgets and npm archive formats and corruption."""
import gzip
import io
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch

import test_tooling
from riseon import config
from riseon.validate import read_archive, read_worktree


class VendorArchiveTests(unittest.TestCase):
    @staticmethod
    def tar(entries, format=tarfile.PAX_FORMAT):
        out = io.BytesIO()
        with tarfile.open(fileobj=out, mode="w", format=format) as archive:
            for name, content in entries:
                member = tarfile.TarInfo(name)
                member.size = len(content)
                archive.addfile(member, io.BytesIO(content))
        return out.getvalue()

    def read(self, data):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "fixture.tgz"
            path.write_bytes(data)
            return read_archive(path)

    def test_native_library_over_source_budget_is_valid(self):
        content = b"\0" * (config.MAX_FILE_BYTES + 1)
        raw = self.tar([("package/package.json", b"{}"), ("package/Firebase/Plugins/native.so", content)])
        files = self.read(gzip.compress(raw, mtime=0))
        self.assertEqual(files["Firebase/Plugins/native.so"], content)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "native.so"
            path.write_bytes(content)
            with self.assertRaisesRegex(ValueError, "Source budget"):
                read_worktree(folder)

    def test_budgets_cover_measured_vendor_with_headroom_under_github_limit(self):
        self.assertLess(270762969, config.MAX_ARCHIVE_BYTES)
        self.assertLess(config.MAX_ARCHIVE_BYTES, 2**31)
        self.assertLess(891556344, config.MAX_ARCHIVE_FILE_BYTES)
        self.assertLess(959139840, config.MAX_ARCHIVE_TOTAL_BYTES)

    def test_pax_and_gnu_long_names_and_dot_prefix(self):
        name = "package/" + "long-directory/" * 12 + "file.txt"
        for format in (tarfile.PAX_FORMAT, tarfile.GNU_FORMAT):
            with self.subTest(format=format):
                raw = self.tar([("./package/package.json", b"{}"), (name, b"payload")], format)
                files = self.read(gzip.compress(raw, mtime=0))
                self.assertEqual(files[name[8:]], b"payload")
                self.assertEqual(files["package.json"], b"{}")

    def test_multiple_gzip_members(self):
        raw = self.tar([("package/package.json", b"{}"), ("package/file", b"payload")])
        cut = 719
        data = gzip.compress(raw[:cut], mtime=0) + gzip.compress(raw[cut:], mtime=0)
        self.assertEqual(self.read(data)["file"], b"payload")

    def test_crc_truncated_gzip_and_truncated_tar_are_rejected(self):
        raw = self.tar([("package/package.json", b"{}"), ("package/file", b"payload")])
        good = gzip.compress(raw, mtime=0)
        corrupt = bytearray(good); corrupt[-8] ^= 1
        for data in (good[:-4], bytes(corrupt), gzip.compress(raw[:1026], mtime=0), good + gzip.compress(b"extra", mtime=0)[:-4]):
            with self.subTest(size=len(data)), self.assertRaises((ValueError, OSError, EOFError, tarfile.TarError)):
                self.read(data)

    def test_file_total_member_count_and_compressed_budgets(self):
        raw = self.tar([("package/package.json", b"{}"), ("package/file", b"payload")])
        data = gzip.compress(raw, mtime=0)
        for field, limit, message in (("MAX_ARCHIVE_BYTES", len(data)-1, "Compressed"),
                                     ("MAX_ARCHIVE_FILE_BYTES", 6, "decompression"),
                                     ("MAX_ARCHIVE_TOTAL_BYTES", len(raw)-1, "total"),
                                     ("MAX_FILES", 1, "member count")):
            with self.subTest(field=field), patch.object(config, field, limit), self.assertRaisesRegex(ValueError, message):
                self.read(data)
        with patch.object(config, "MAX_ARCHIVE_BYTES", len(data)), patch.object(config, "MAX_ARCHIVE_FILE_BYTES", 7), patch.object(config, "MAX_ARCHIVE_TOTAL_BYTES", len(raw)):
            self.assertEqual(self.read(data)["file"], b"payload")

    def test_normalized_duplicates_and_traversal_still_rejected(self):
        for name in ("./package/package.json", "./package/../escape", "./../escape"):
            raw = self.tar([("package/package.json", b"{}"), (name, b"payload")])
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.read(gzip.compress(raw, mtime=0))
