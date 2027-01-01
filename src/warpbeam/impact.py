"""Pure impact calculation over validated claims and expanded evidence indexes."""


def affected(claims, basis, changed):
    """Keep manifest order (not topological order) and the caller's index order."""
    for claim in claims:
        indexes = [i for i in basis[claim["id"]] if i in changed]
        if indexes:
            yield claim, indexes


def review(claims, basis, changed):
    return [{"id": row["id"], "indexes": indexes}
            for row, indexes in affected(claims, basis, changed)]
