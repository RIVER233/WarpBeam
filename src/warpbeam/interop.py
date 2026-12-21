"""Host-side bindings for one immutable, reader-scoped external index."""
from collections.abc import Iterable, Sequence
import re
from typing import Any

from . import audit
from .contracts.evidence import Reference
from .sdk import ScopedReader, ValidationError


def _key(value):
    if not isinstance(value, str) or not value.strip():
        raise ValidationError("invalid_identifier", status=422)
    return value


class SourceMap:
    """Load trusted (external ID, ordered audit items) pairs. Never infer from search text."""

    def __init__(self, index_id: str, snapshot_id: str,
                 bindings: Iterable[tuple[str, Sequence[dict[str, Any]]]]):
        self._index = _key(index_id)
        if not isinstance(snapshot_id, str) or not re.fullmatch("[0-9a-f]{64}", snapshot_id):
            raise ValidationError("invalid_snapshot", status=422)
        self._snapshot = snapshot_id
        self._rows: dict[str, list[dict[str, Any]] | None] = {}
        for key, items in bindings:
            _key(key)
            if (not isinstance(items, (list, tuple)) or not 1 <= len(items) <= audit.LIMIT
                    or not all(map(audit._valid, items))):
                raise ValidationError("invalid_binding", status=422)
            try:
                refs = [Reference.parse(i["ref"]) for i in items]
            except ValueError:
                raise ValidationError("invalid_binding", status=422) from None
            if len({(r.domain, r.doc_id, r.revision, r.sha256) for r in refs}) != 1:
                raise ValidationError("mixed_source", status=422)
            row = [dict(i) for i in items]
            if key not in self._rows:
                self._rows[key] = row
            elif self._rows[key] != row:
                self._rows[key] = None

    def resolve(self, reader: ScopedReader, index_id: str, hits: Sequence[str]) -> dict[str, Any]:
        """Preserve hit order. A failed span suppresses that entire external chunk."""
        if index_id != self._index:
            raise ValidationError("wrong_index", status=422)
        if not isinstance(hits, (list, tuple)) or len(hits) > audit.LIMIT:
            raise ValidationError("invalid_arguments", status=422)
        rows = [self._rows.get(_key(key), []) for key in hits]
        items = [item for row in rows if row for item in row]
        if len(items) > audit.LIMIT:
            raise ValidationError("batch_too_large", status=422)
        checked = reader.resolve_evidence(items, snapshot_id=self._snapshot)
        results = []
        offset = 0
        for row in rows:
            if not row:
                results.append({"status": "ambiguous" if row is None else "unmapped"})
                continue
            evidence = checked["results"][offset:offset + len(row)]
            offset += len(row)
            issues = [dict(index=i, status=r["status"]) for i, r in enumerate(evidence) if r["status"] != "ok"]
            results.append(dict(status="needs_review", issues=issues) if issues
                           else dict(status="located", evidence=evidence))
        return dict(schema="leads/1", snapshot_id=self._snapshot, results=results)
