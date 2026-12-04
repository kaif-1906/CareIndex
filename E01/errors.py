"""Engine 1 - exceptions.

A search that finds nothing is NOT an error (it returns an empty list).
These are raised only for genuine faults.
"""


class E1Error(Exception):
    """Base class for Engine 1 errors."""


class StoreError(E1Error):
    """Engine 3 could not be reached or returned unusable data."""


class IndexBuildError(E1Error):
    """The index could not be built; the previous index (if any) stays active."""


class IndexCorruptError(E1Error):
    """A saved index file failed its checksum or consistency checks."""


class IndexNotReadyError(E1Error):
    """search() was called before any index was built or loaded."""
