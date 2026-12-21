import hashlib
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from warpbeam import WarpBeam, ValidationError, inplace
from warpbeam.contracts import SourceError


@unittest.skipUnless(os.name == "posix", "descriptor-relative file access")
class Objects(unittest.TestCase):
    def test_streamed_identity_and_separate_text_budget(self):
        with tempfile.TemporaryDirectory() as tmp:
            wb = WarpBeam(Path(tmp) / "state")
            root = Path(tmp) / "media"
            root.mkdir()
            file = root / "render.bin"
            with file.open("wb") as stream:
                stream.write(b"private-render-marker")
                stream.truncate(40 * 1024**2)
            with file.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()

            def bind(rev):
                return inplace.bind(wb.home, "lab", "clip", rev, root, file.name, media_type="video/mp4")

            obj = bind(1)["object"]
            self.assertEqual(obj["sha256"], digest)
            self.assertEqual(obj["size"], file.stat().st_size)
            self.assertEqual(bind(1)["status"], "duplicate")
            self.assertNotIn(b"private-render-marker", (wb.home / "sources.sqlite").read_bytes())
            (root / "caption.md").write_text("Trial caption")
            inplace.bind(wb.home, "lab", "caption", 1, root, "caption.md")
            with self.assertRaisesRegex(SourceError, "conflict"):
                inplace.bind(wb.home, "lab", "clip", 2, root, "caption.md")
            with self.assertRaises(ValidationError):
                wb.grant("wide", "lab", object_mib=1)
            grant = wb.grant("reader", "lab", documents=["clip", "caption"], in_place=True, object_mib=50)
            reader = wb.reader(grant["token"])
            with patch.object(inplace, "_read", wraps=inplace._read) as reads:
                self.assertEqual(reader.search("Trial")["results"][0]["doc_id"], "caption")
                self.assertEqual(reads.call_count, 1)
            with patch.object(inplace, "_read", side_effect=AssertionError):
                self.assertEqual(reader.describe()["object_mib"], 50)
                self.assertEqual(reader.describe()["registered_objects"], [obj])
                text = wb.grant("text", "lab", documents=["caption"], in_place=True)
                self.assertEqual(wb.reader(text["token"]).describe()["registered_objects"], [])
            self.assertEqual(inplace.status(wb.home, "lab", "clip")["status"], "current")
            file.rename(root / "moved.bin")
            file = root / "moved.bin"
            self.assertEqual(bind(1)["status"], "relocated")
            self.assertEqual(inplace.withdraw(wb.home, "lab", "clip", 2)["status"], "withdrawn")
            self.assertEqual(bind(3)["object"]["revision"], 3)
