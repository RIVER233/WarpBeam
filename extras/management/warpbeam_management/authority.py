"""Single-writer owner checkpoint, kept outside the backup and its rollback domain."""
import hashlib
import json
import os
from pathlib import Path
import time

from .catalog import read_plan, require
from . import notebooks
from .recovery import directory, load, regular


def _prefix(events):
    return hashlib.sha256(json.dumps(events, sort_keys=True, allow_nan=False).encode()).hexdigest()


def _checkpoint(journal, digest):
    start, end, events = (journal[k] for k in ("after", "through", "events"))
    generation = journal.get("generation", end)
    require(journal["schema"] in ("decisions/1", "decisions/2") and type(generation) is int and generation >= 0
            and type(start) is int and type(end) is int and 0 <= start <= end
            and isinstance(events, list) and len(events) == end - start, "decision_gap")
    for seq, event in enumerate(events, start + 1):
        require(type(event["seq"]) is int and event["seq"] == seq, "decision_gap")
        require(event["action"] in ("revoke", "withdraw"), "unsupported_decision")
    scope = {k: journal[k] for k in ("pin", "binding", "epoch", "domain", "after")}
    checkpoint = dict(schema="authority/1", scope=scope, through=end, generation=generation,
                      prefix=_prefix(events), digest=digest)
    if journal["schema"] == "decisions/2":
        section = notebooks.validate(journal)
        scope["notebook"] = section["scope"]
        checkpoint.update(notebook_through=section["through"], notebook_prefix=_prefix(section["events"]))
    else:
        require("notebook" not in journal, "wrong_notebook")
    return checkpoint


def _read(path):
    require(regular(path), "authority_unavailable")
    row = read_plan(path, 4096, "authority_unavailable")
    require(row["schema"] == "authority/1", "authority_unavailable")
    return row


def _pending(path):
    return path.with_name(path.name + ".pending")


def advance(authority, decisions, digest, *, initialize=False):
    """Owner only. Never called by a restore. A stranded pending file blocks readers."""
    path = Path(authority).absolute()
    require(directory(path.parent) and path != Path(decisions).resolve(), "invalid_authority")
    journal = load(Path(decisions), digest)
    new = _checkpoint(journal, digest)
    require(type(journal["expires"]) is int and time.time() < journal["expires"], "decisions_stale")
    require(len(json.dumps(new)) <= 4096, "invalid_authority")
    pending = _pending(path)
    with pending.open("x", encoding="ascii") as file:
        try:
            if initialize:
                require(not os.path.lexists(path), "authority_exists")
            else:
                old = _read(path)
                expected = dict(new["scope"])
                # An owner can extend a document checkpoint once, never drop or switch its notebook.
                if "notebook" not in old["scope"]:
                    expected.pop("notebook", None)
                require(old["scope"] == expected, "wrong_decisions")
                count = old["through"] - journal["after"]
                require(new["through"] >= old["through"] and
                        (new == old or new["generation"] > old["generation"]), "authority_rollback")
                require(old["prefix"] == _prefix(journal["events"][:count]), "authority_fork")
                if "notebook_through" in old:
                    size = old["notebook_through"]
                    require(new["notebook_through"] >= size, "authority_rollback")
                    require(old["notebook_prefix"] == _prefix(journal["notebook"]["events"][:size]),
                            "authority_fork")
            json.dump(new, file, sort_keys=True)
            file.flush()
            os.fsync(file.fileno())
        except Exception:
            file.close()
            pending.unlink()
            raise
    pending.replace(path)
    return {"through": new["through"], "generation": new["generation"]}


def guard(authority, bundle, decisions, journal, digest):
    path = Path(authority).absolute()
    require(directory(path.parent) and not path.resolve().is_relative_to(Path(bundle).resolve())
            and path.resolve() != decisions.resolve(), "invalid_authority")
    expected = _checkpoint(journal, digest)

    def check():
        require(not os.path.lexists(_pending(path)), "authority_unavailable")
        require(_read(path) == expected, "authority_mismatch")
        require(not os.path.lexists(_pending(path)), "authority_unavailable")

    return check
