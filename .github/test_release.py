"""Release gates must stop before gh, including for history-only and nested leaks."""
import hashlib
import io
import json
import os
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
    def test_only_ephemeral_pr_author_can_use_display_name(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(release, "os") as runner:
            runner.environ = {}
            root = Path(tmp).resolve() / "repo"
            root.mkdir()
            self.enterContext(patch.object(release, "ROOT", root))

            def git(*args, **env):
                return subprocess.check_output(
                    ["git", "-c", "user.name=demo", "-c", "user.email=demo@users.noreply.github.com", *args],
                    cwd=root, env=dict(os.environ, **env), stderr=subprocess.PIPE).decode().strip()

            git("init", "-q")
            git("commit", "--allow-empty", "-qm", "base")
            base = git("rev-parse", "HEAD")
            git("commit", "--allow-empty", "-qm", "topic")
            head = git("rev-parse", "HEAD")
            event = root.parent / "event.json"
            event.write_text(json.dumps(dict(number=7, pull_request=dict(
                base=dict(sha=base), head=dict(sha=head)))))
            runner.environ.update(GITHUB_EVENT_NAME="pull_request", GITHUB_ACTIONS="true",
                              GITHUB_REF="refs/pull/7/merge", GITHUB_EVENT_PATH=str(event))

            def merge(message="test merge", committer="GitHub", parents=(base, head)):
                sha = git("commit-tree", "HEAD^{tree}", "-p", parents[0], "-p", parents[1], "-m", message,
                          GIT_AUTHOR_NAME="Display Name", GIT_AUTHOR_EMAIL="123+demo@users.noreply.github.com",
                          GIT_COMMITTER_NAME=committer, GIT_COMMITTER_EMAIL="noreply@github.com")
                git("checkout", "-q", "--detach", sha)
                runner.environ["GITHUB_SHA"] = sha
                return sha

            sha = merge()
            git("update-ref", "refs/remotes/pull/7/merge", sha)
            release.source(check_preview=True)
            with self.assertRaisesRegex(SystemExit, "public login"):
                release.source()
            with patch.object(sys, "argv", ["release", "--assets", tmp]):
                with self.assertRaisesRegex(SystemExit, "public login"):
                    release.main()
            for key, value in (("GITHUB_EVENT_NAME", "push"), ("GITHUB_SHA", head),
                               ("GITHUB_REF", "refs/pull/8/merge"), ("GITHUB_EVENT_PATH", "")):
                with patch.dict(runner.environ, {key: value}), self.assertRaisesRegex(SystemExit, "public login"):
                    release.source(check_preview=True)
            git("tag", "retained", sha)
            with self.assertRaisesRegex(SystemExit, "public login"):
                release.source(check_preview=True)
            git("tag", "-d", "retained")
            git("update-ref", "-d", "refs/remotes/pull/7/merge")
            for options in (dict(parents=(head, base)), dict(committer="demo")):
                merge(**options)
                with self.assertRaisesRegex(SystemExit, "public login"):
                    release.source(check_preview=True)
            merge(message="/" + "home/" + "private-example")
            with self.assertRaisesRegex(SystemExit, "private path"):
                release.source(check_preview=True)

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
