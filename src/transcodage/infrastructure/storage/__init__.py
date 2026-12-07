"""Adaptateurs de stockage binaire (disque local, extensible S3/R2)."""

from transcodage.infrastructure.storage.local_storage import LocalStorageBackend, StorageBackend

__all__ = ["LocalStorageBackend", "StorageBackend"]
