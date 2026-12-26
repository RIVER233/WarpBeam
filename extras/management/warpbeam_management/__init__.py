"""Optional owner-side catalog. Reader access stays inside the scoped SDK."""
from .catalog import Catalog, CatalogError, Target

__all__ = ["Catalog", "CatalogError", "Target"]
