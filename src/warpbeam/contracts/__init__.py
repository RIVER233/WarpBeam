"""Closed input format shared by local sources and future transports."""
import json
import re
from dataclasses import asdict, dataclass, fields


class SourceError(ValueError):
    """Stable public error code without user-controlled paths."""


def identity(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", value):
        raise SourceError("invalid_event")
    return value


def unique_keys(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise SourceError("invalid_event")
    return result


@dataclass(frozen=True)
class Event:
    schema: str
    source_id: str
    doc_id: str
    operation: str
    revision: int
    media_type: str
    sha256: str

    def __post_init__(self):
        identity(self.source_id)
        identity(self.doc_id)
        if (self.schema != "source/1" or self.operation not in ("upsert", "withdraw")
                or type(self.revision) is not int or not 1 <= self.revision < 2**63
                or self.media_type not in ("text/plain", "text/markdown", "application/pdf")
                or not isinstance(self.sha256, str)
                or not re.fullmatch("[0-9a-f]{64}", self.sha256)):
            raise SourceError("invalid_event")

    @classmethod
    def parse(cls, data):
        if not isinstance(data, dict) or set(data) != {f.name for f in fields(cls)}:
            raise SourceError("invalid_event")
        return cls(**data)

    @classmethod
    def load(cls, path):
        if path.is_dir():  # Windows reports PermissionError for an open directory.
            raise SourceError("invalid_event")
        try:
            with path.open("rb") as stream:
                raw = stream.read(16385)
        except FileNotFoundError:
            raise SourceError("missing") from None
        except IsADirectoryError:
            raise SourceError("invalid_event") from None
        if len(raw) > 16384:
            raise SourceError("invalid_event")
        try:
            data = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_keys)
        except (ValueError, RecursionError):
            raise SourceError("invalid_event") from None
        return cls.parse(data)

    def canonical(self):
        return json.dumps(asdict(self), sort_keys=True, separators=(",", ":"))
