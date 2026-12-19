"""Backend-independent source contract. Authorization is a separate reader capability."""
from typing import Protocol, runtime_checkable

from .contracts import Event


@runtime_checkable
class SourceBackend(Protocol):
    """Owner operations. Each mutation is one atomic durability boundary."""

    def apply_bytes(self, event: Event, payload: bytes | None) -> str:
        """Publish verified content and projections, or withdraw with payload=None."""
        ...

    def status(self, source_id: str, doc_id: str) -> dict:
        """Return the current event, including a withdrawal watermark."""
        ...

    def search(self, query: str, *, domain: str | None = None, limit: int = 10,
               mode: str = "lexical", strict: bool = False) -> dict:
        """Return snapshot-bound current hits only."""
        ...

    def resolve(self, ref: str, *, domain: str | None = None) -> dict:
        """Never retarget a stale reference to the new head."""
        ...

    def read(self, ref: str, *, domain: str | None = None, offset: int = 0, limit: int = 5) -> dict:
        """Page over the reference's current revision."""
        ...
