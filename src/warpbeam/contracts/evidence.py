"""Stable, local evidence references and failure semantics."""
from dataclasses import dataclass
import re

from . import identity, SourceError

HTTP = {"ok": 200, "stale": 409, "missing": 404, "denied": 403, "unresolved": 422}
EXIT = {"ok": 0, "stale": 5, "missing": 4, "denied": 6, "unresolved": 2}


@dataclass(frozen=True)
class Reference:
    domain: str
    doc_id: str
    revision: int
    sha256: str
    chunk_id: str

    def __str__(self):
        return f"wb1:{self.domain}:{self.doc_id}:{self.revision}:{self.sha256}:{self.chunk_id}"

    @classmethod
    def parse(cls, value):
        if not isinstance(value, str) or len(value) > 420:
            raise SourceError("unresolved")
        parts = value.split(":")
        if (len(parts) != 6 or parts[0] != "wb1"
                or not re.fullmatch("[1-9][0-9]{0,18}", parts[3])
                or int(parts[3]) >= 2**63
                or not all(re.fullmatch("[0-9a-f]{64}", v) for v in parts[4:])):
            raise SourceError("unresolved")
        return cls(identity(parts[1]), identity(parts[2]), int(parts[3]), *parts[4:])


def resolution(status, **fields):
    return {"schema": "resolve/1", "status": status, "http_status": HTTP[status], **fields}
