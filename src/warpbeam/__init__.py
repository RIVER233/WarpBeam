"""WarpBeam local-first, revision-aware evidence engine."""

__version__ = "0.2.0rc1+s2.canvas10"

__all__ = [
    "__version__",
    "WarpBeam",
    "ScopedReader",
    "WarpBeamError",
    "StaleEvidenceError",
    "UnauthorizedError",
    "ConflictError",
    "ValidationError",
]


def __getattr__(name: str):
    if name in __all__ and name != "__version__":
        from . import sdk

        return getattr(sdk, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
