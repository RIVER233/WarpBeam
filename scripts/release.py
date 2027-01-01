"""Offline privacy checks for release inputs. Publish only by explicit request."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tarfile
import tempfile
import zipfile


ROOT = Path(__file__).resolve().parents[1]
PRIVATE = re.compile(
    rb"(?<!\w)[a-z]:[\\/]+[^\\/\s\"']+[\\/]|[\\/]{2,}wsl(?:\.localhost|\$)[\\/]"
    rb"|/(?:home|mnt|Users|root)/[^\s/\"'\x60]+|\\{2,}\w[\w.$-]*\\+[\w.$-]+\\+"
    rb"|-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----"
    rb"|\b(?:gh[pousr]_|github_pat_|sk-(?:proj-)?|xox[baprs]-)[\w-]{16,}"
    rb"|\b(?:AKIA|ASIA)[A-Z0-9]{16}\b|\bAIza[\w-]{35}\b"
    rb"|\b(?:api[_-]?key|access[_-]?token|token|password|secret)[\"']?[ \t]*[:=][ \t]*"
    rb"(?:[\"']([\w./+=-]{12,})[\"']|[\w/+=-]{16,}(?![\w.(]))"
    rb"|\bBearer\s+[\w.+=/-]{16,}"
    rb"|(?<![\w.+-])(?!(?:noreply@github\.com|[\w+-]+@users\.noreply\.github\.com)(?![\w.-]))"
    rb"[\w.+-]{1,64}@[\w.-]+\.[a-z]{2,}\b",
    re.I)
LOCAL = {".git", ".agents", ".codex", "agent.md", "agents.md", ".env", ".aws", ".ssh",
         ".claude", "claude.md", ".cursor", ".idea", ".vscode", "credentials.json",
         ".warpbeam", "profiles", "services.json", "wb-data", "id_rsa", "id_ed25519"}
# Reviewed historical screenshots and animations. A changed byte requires a new review.
IMAGES = {
    b"76d4aa05da5c36e4730b0b295faa9b7ec9732656", b"fbfc80f6af7b8787c1ded5179a89c9b934ca5e25",
    b"88b9598ba954e8d0489ead49aea2d93520b2e7ee", b"0793f37f0f3b6b0b08e33e508ad4e2e8fcfe52ea",
    b"910305e34912aacca5161a453e5f355f1788cc69", b"17b8e300ff73d5bf4573435a26fb163661a0cd51",
    b"16891ac5f5882040ded642cb1568c01cf4bbc0a1", b"e77ef5b204bb9e584ab48550203b60265cf98bdc",
    b"4f6a335bde5e3a6979a2d6f27157f543e5e1655b", b"fee12359c50fa90ed5c6354474f556f80eac7ae5",
}
FIXTURES = {b"secret-marker", b"sk-parser-secret-1234", b"temporary-test-value", b"AIza-test-gemini-9999"}
IDENTITY = re.compile(
    rb"(?:([\w-]+(?:\[bot\])?) <(?:\d+\+)?\1@users\.noreply\.github\.com>"
    rb"|GitHub <noreply@github\.com>) \d+ [+-]\d{4}", re.I)


def require(ok, reason):
    if not ok:
        raise SystemExit("Release blocked: " + reason)


def content(data, where):
    # Never echo a matched string, file name or commit message into CI logs.
    for match in PRIVATE.finditer(data):
        require((match[1] or match[0]) in FIXTURES,
                f"{where}: private path, contact or credential")
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        raise SystemExit(f"Release blocked: {where}: unreviewed binary") from None
    require(b"\0" not in data, f"{where}: unreviewed binary")


def path_check(name, where):
    content(name.encode(), where)
    for part in name.casefold().split("/"):
        require(part and part not in (".", "..") and "\\" not in part and ":" not in part
                and part.rstrip(" .") == part and part not in LOCAL and not part.startswith(".env.")
                and not part.endswith((".key", ".pem", ".pyc", ".p12", ".pfx", ".bundle", ".db", ".backups", ".inbox"))
                and ".sqlite" not in part, f"{where}: local or invalid file name")


def git(*args, data=None):
    result = subprocess.run(["git", "--no-replace-objects", *args], cwd=ROOT,
                            input=data, capture_output=True)
    require(result.returncode == 0, "cannot inspect complete Git history")
    return result.stdout


def preview_merge():
    """Identify only the detached, ephemeral merge built for this Actions PR run."""
    env = os.environ
    if env.get("GITHUB_ACTIONS") != "true" or env.get("GITHUB_EVENT_NAME") != "pull_request":
        return None
    ref = env.get("GITHUB_REF", "")
    sha = env.get("GITHUB_SHA", "")
    if not re.fullmatch(r"refs/pull/[1-9][0-9]*/merge", ref) or not re.fullmatch("[0-9a-f]{40}", sha):
        return None
    if git("rev-parse", "HEAD").strip() != sha.encode():
        return None
    try:
        event = json.loads(Path(env["GITHUB_EVENT_PATH"]).read_bytes())
        pr = event["pull_request"]
        parents = [pr["base"]["sha"], pr["head"]["sha"]]
        if ref != f"refs/pull/{event['number']}/merge" or any(
                not re.fullmatch("[0-9a-f]{40}", p) for p in parents):
            return None
    except (KeyError, TypeError, OSError, ValueError):
        return None
    # Any other ref retaining the object makes it part of durable history.
    refs = git("for-each-ref", "--contains=" + sha, "--format=%(refname)").splitlines()
    if set(refs) - {ref.encode(), ref.replace("refs/", "refs/remotes/", 1).encode()}:
        return None
    return sha.encode(), [p.encode() for p in parents]


def preview_author(oid, lines, preview):
    if not preview or oid != preview[0]:
        return False
    if [line[7:] for line in lines if line.startswith(b"parent ")] != preview[1]:
        return False
    committers = [line for line in lines if line.startswith(b"committer ")]
    authors = [line for line in lines if line.startswith(b"author ")]
    return (len(committers) == len(authors) == 1
            and re.fullmatch(rb"committer GitHub <noreply@github\.com> \d+ [+-]\d{4}", committers[0])
            and re.fullmatch(rb"author [^<>\r\n]+ <(?:\d+\+)?[\w-]+@users\.noreply\.github\.com> \d+ [+-]\d{4}",
                             authors[0]) is not None)


def source(*, check_preview=False):
    require(git("rev-parse", "--is-shallow-repository").strip() == b"false",
            "full Git history required")
    require(Path(git("rev-parse", "--show-toplevel").decode().strip()).resolve() == ROOT,
            "unexpected checkout")
    content(git("for-each-ref", "--format=%(refname)"), "Git refs")
    preview = preview_merge() if check_preview else None
    files = []
    for raw in git("ls-files", "-z", "--cached", "--others", "--exclude-standard").split(b"\0")[:-1]:
        name = raw.decode()
        path = ROOT / name
        where = "source " + hashlib.sha256(raw).hexdigest()[:12]
        path_check(name, where)
        require(path.is_file() and path.resolve() == path, f"{where}: missing or linked file")
        content(path.read_bytes(), where)
        files.append(path)

    # Read every tree entry, even if Git has already seen the same blob under a safe name.
    ids = git("rev-list", "--objects", "--no-object-names", "--all", "--indexed-objects", "HEAD")
    objects = io.BytesIO(git("cat-file", "--batch", data=ids))
    for oid in ids.splitlines():
        header = objects.readline().split()
        require(len(header) == 3 and header[0] == oid, "missing Git object")
        data = objects.read(int(header[2]))
        require(objects.read(1) == b"\n", "incomplete Git object")
        where = "Git " + header[1].decode() + " " + oid[:12].decode()
        if header[1] == b"tree":
            pos = 0
            while pos < len(data):
                end = data.index(b"\0", pos)
                mode, name = data[pos:end].split(b" ", 1)
                require(mode in (b"40000", b"100644", b"100755"), f"{where}: link or submodule")
                path_check(name.decode(), where)
                pos = end + len(oid) // 2 + 1
        elif oid not in IMAGES:
            content(data, where)
            if header[1] in (b"commit", b"tag"):
                lines = data.partition(b"\n\n")[0].splitlines()
                for line in lines:
                    field, _, value = line.partition(b" ")
                    if field in (b"author", b"committer", b"tagger"):
                        if field == b"author" and header[1] == b"commit" and preview_author(oid, lines, preview):
                            continue
                        require(IDENTITY.fullmatch(value), f"{where}: use public login and GitHub noreply")
    print(f"Privacy OK: {len(files)} source files, {len(ids.splitlines())} Git objects")
    return files


def archive(name, data):
    """Return verified members for existing package and manifest checks."""
    try:
        return _archive(name, data)
    except (OSError, EOFError, ValueError, RuntimeError, tarfile.TarError, zipfile.BadZipFile):
        raise SystemExit("Release blocked: unreadable archive") from None


def _archive(name, data):
    files = {}
    seen = set()

    def member(path, payload):
        path_check(path, "archive")
        require(path.casefold() not in seen, "duplicate archive entry")
        seen.add(path.casefold())
        if payload is not None:
            if path.endswith((".whl", ".tar.gz", ".zip")):
                require(name.endswith(".zip") and not path.endswith(".zip"), "unexpected nested archive")
                archive(path.rsplit("/", 1)[-1], payload)
            else:
                content(payload, "archive member")
            files[path] = payload

    if name.endswith(".tar.gz"):
        # gzip can store the builder's path or comments outside of the tar headers.
        require(data[3:4] == b"\0" or (data[3:4] == b"\x08" and
                data.startswith(name.removesuffix(".gz").encode() + b"\0", 10)), "gzip metadata")
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
            for m in tar:
                require((m.isfile() or m.isdir()) and not (m.uid or m.gid or m.uname or m.gname
                        or m.linkname or m.pax_headers.keys() - {"mtime", "path"})
                        and re.fullmatch(r"\d+(\.\d+)?", m.pax_headers.get("mtime", "0")), "tar owner or metadata")
                member(m.name, tar.extractfile(m).read() if m.isfile() else None)
    else:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            require(not z.comment, "ZIP comment")
            for m in z.infolist():
                require(m.orig_filename == m.filename and not (m.extra or m.comment)
                        and stat.S_IFMT(m.external_attr >> 16) in (0, stat.S_IFREG), "ZIP metadata or link")
                member(m.filename, z.read(m))
    require(files, "empty archive")
    return files


def manifest(files):
    checksums = {}
    content(files["SHA256SUMS"], "checksums")
    for line in files["SHA256SUMS"].decode().splitlines():
        digest, separator, name = line.partition("  ")
        require(separator and name not in checksums, "invalid or duplicate checksum")
        checksums[name] = digest
    require(checksums == {n: hashlib.sha256(b).hexdigest() for n, b in files.items()
                          if n != "SHA256SUMS"}, "incomplete or incorrect SHA256SUMS")


def candidate(folder):
    # Verify the same bytes we will upload, including the independent recovery copy.
    files = {}
    for path in folder.iterdir():
        require(path.is_file() and path.resolve() == path.absolute(), "unexpected release entry")
        path_check(path.name, "release")
        files[path.name] = path.read_bytes()
    bundles = [n for n in files if re.fullmatch(r"warpbeam-\d+\.\d+\.\d+(?:rc\d+)?\.zip", n)]
    management = [n for n in files if re.fullmatch(r"warpbeam_management-\d+\.\d+\.\d+-py3-none-any\.whl", n)]
    require(len(bundles) == len(management) == 1, "expected offline ZIP and management wheel")
    stem = bundles[0][:-4]
    packages = {stem + ".tar.gz", stem + "-py3-none-any.whl", management[0]}
    require(files.keys() == packages | {bundles[0], "SHA256SUMS"}, "unexpected release file set")
    manifest(files)
    members = archive(bundles[0], files[bundles[0]])
    inner = {n.removeprefix(stem + "/"): b for n, b in members.items() if n.startswith(stem + "/")}
    require(len(inner) == len(members) and {"COMMIT", "SHA256SUMS", "RECOVERY.md"} <= inner.keys()
            and any(n.startswith("rollback/") and n.endswith(".whl") for n in inner), "invalid bundle")
    manifest(inner)
    require(all(inner.get(n) == files[n] for n in packages), "embedded packages differ")
    require(inner["COMMIT"].strip() == git("rev-parse", "HEAD").strip(), "wrong bundle commit")
    print("Privacy OK: complete release and embedded archives")
    return "v" + stem.removeprefix("warpbeam-"), files


def publish(tag, files, notes):
    content(notes, "release notes")
    require(not git("status", "--porcelain"), "publish from a clean checkout")
    require(git("rev-parse", tag + "^{commit}") == git("rev-parse", "HEAD"), "wrong release tag")
    digest = hashlib.sha256(files["SHA256SUMS"]).hexdigest().encode()
    require(digest in git("tag", "-l", tag, "--format=%(contents)"), "tag must pin SHA256SUMS")
    repo = "RIVER233/WarpBeam"
    refs = git("ls-remote", "--refs", "https://github.com/" + repo + ".git", "refs/heads/*", "refs/tags/*")
    content(refs, "remote refs")
    remote = {ref: oid for oid, ref in (line.split() for line in refs.splitlines())}
    require(remote.get(b"refs/tags/" + tag.encode()) == git("rev-parse", tag).strip()
            and set(remote.values()) <= set(git("for-each-ref", "--format=%(objectname)").splitlines()),
            "fetch all remote branches and tags first")
    with tempfile.TemporaryDirectory() as tmp:
        for name, data in files.items():
            (Path(tmp) / name).write_bytes(data)
        subprocess.run(["gh", "release", "create", tag, "--repo", repo, "--verify-tag",
                        "--notes-file", "-", *sorted(files)], cwd=tmp, input=notes, check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--assets", type=Path, help="check the final release directory")
    parser.add_argument("--publish", type=Path, metavar="NOTES", help="publish verified assets with these notes")
    args = parser.parse_args()
    if args.publish and not args.assets:
        parser.error("--publish requires --assets")
    source(check_preview=args.assets is None)
    if args.assets:
        tag, files = candidate(args.assets)
        if args.publish:
            publish(tag, files, args.publish.read_bytes())


if __name__ == "__main__":
    main()
