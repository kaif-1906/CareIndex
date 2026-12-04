"""Engine 1 (E1) - Index & Ranking for CareIndex.

Builds an in-memory (optionally persistent) inverted index from E3's
read-only store.py functions and ranks diseases with BM25.
"""

from .engine import E1Engine, MODES, METHODS
from .errors import (
    E1Error,
    IndexBuildError,
    IndexCorruptError,
    IndexNotReadyError,
    StoreError,
)
from .index import InvertedIndex

__all__ = [
    "E1Engine", "InvertedIndex", "MODES", "METHODS",
    "E1Error", "IndexBuildError", "IndexCorruptError", "IndexNotReadyError", "StoreError",
]
