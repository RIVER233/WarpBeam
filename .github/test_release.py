"""Release gates must stop before gh, including for history-only and nested leaks."""
import hashlib
import io
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import release


def wheel(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, body in files.items():
            z.writestr(name, body)
    return buf.getvalue()


def sdist(owner=""):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        item = tarfile.TarInfo("project/README.md")
        item.uname = owner
        tar.addfile(item)
    return buf.getvalue()


def checksummed(files):
    return dict(files, SHA256SUMS=b"".join(
        hashlib.sha256(data).hexdigest().encode() + b"  " + name.encode() + b"\n"
        for name, data in files.items()))


class ReleaseTest(unittest.TestCase):
    def test_privacy_gate(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(release, "ROOT", Path(tmp).resolve()):
            root = release.ROOT

            def git(*args):
                return subprocess.check_output(["git", "-c", "user.name=demo", "-c",
                    "user.email=demo@users.noreply.github.com", *args], cwd=root)

            git("init", "-q")
            readme = root / "README.md"
            readme.write_bytes(b"public")
            git("add", ".")
            git("commit", "-qm", "clean")
            head = git("rev-parse", "HEAD")
            leak = b"/" + b"home/" + b"private-example"
            readme.write_bytes(leak)
            with self.assertRaisesRegex(SystemExit, "source"):
                release.source()
            readme.write_bytes(b"public")

            # Reuse the clean blob under a forbidden name reachable only by a tag.
            git("checkout", "-q", "--detach")
            git("mv", "README.md", "AgEnTs.MD")
            git("commit", "-qm", "rename")
            git("tag", "old")
            git("checkout", "-q", "--detach", head.strip().decode())
            with self.assertRaisesRegex(SystemExit, "Git tree"):
                release.source()
            git("tag", "-d", "old")

            assets = root / "build"
            assets.mkdir()
            (root / ".gitignore").write_bytes(b"build/\n")
            core = wheel({"demo.py": b"pass"})
            stem = "warpbeam-1.0.0"
            for owner, text in (("", b"public"), ("private-example", b"public"), ("", leak)):
                packages = {stem + "-py3-none-any.whl": core, stem + ".tar.gz": sdist(owner),
                            "warpbeam_management-1.0.0-py3-none-any.whl": core}
                inside = checksummed({**packages, "COMMIT": head, "RECOVERY.md": b"notes",
                                      "rollback/previous.whl": wheel({"demo.py": text})})
                bundle = wheel({stem + "/" + n: b for n, b in inside.items()})
                for n, b in checksummed({**packages, stem + ".zip": bundle}).items():
                    (assets / n).write_bytes(b)
                if not owner and text != leak:
                    self.assertEqual(release.candidate(assets)[0], "v1.0.0")
                    continue
                argv = ["release", "--assets", str(assets), "--publish", str(readme)]
                with patch.object(sys, "argv", argv), patch.object(release, "publish") as publish:
                    with self.assertRaisesRegex(SystemExit, "tar owner|archive member") as failure:
                        release.main()
                    self.assertNotIn("private-example", str(failure.exception))
                    publish.assert_not_called()


if __name__ == "__main__":
    unittest.main()
