from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class User:
    """Entité utilisateur propriétaire des jobs de transcodage."""

    user_id: str
    email: str
    username: str
    password_hash: str
    is_active: bool
    created_at: datetime
