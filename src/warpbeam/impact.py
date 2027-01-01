"""Pure impact calculation over validated claims and expanded evidence indexes."""

from collections import deque


def path(claims, claim_id, index):
    """One shortest declared path. Break ties in depends_on order, never enumerate paths."""
    rows = {row["id"]: row for row in claims}
    queue = deque([[claim_id]])
    seen = {claim_id}
    while queue:
        chain = queue.popleft()
        row = rows[chain[-1]]
        if index in row["requires"]:
            return chain
        for parent in row.get("depends_on", ()):
            if parent not in seen:
                seen.add(parent)
                queue.append([*chain, parent])
    raise ValueError("unreachable evidence index")


def affected(claims, basis, changed):
    """Keep manifest order (not topological order) and the caller's index order."""
    for claim in claims:
        indexes = [i for i in basis[claim["id"]] if i in changed]
        if indexes:
            yield claim, indexes


def review(claims, basis, changed):
    return [{"id": row["id"], "indexes": indexes}
            for row, indexes in affected(claims, basis, changed)]
