from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import secrets
from typing import Any

from transcodage.domain.common.exceptions import AuthenticationError


class PasswordHasher:
    """Hachage et vérification sécurisés de mots de passe via scrypt + sel aléatoire."""

    _N = 2**14
    _R = 8
    _P = 1
    _DKLEN = 64

    def hash_password(self, password: str) -> str:
        if not password or len(password) < 6:
            raise ValueError("Password must be at least 6 characters long")
        salt = secrets.token_bytes(16)
        derived = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=self._N,
            r=self._R,
            p=self._P,
            dklen=self._DKLEN,
        )
        return f"scrypt${salt.hex()}${derived.hex()}"

    def verify_password(self, password: str, stored_hash: str) -> bool:
        try:
            scheme, salt_hex, expected_hex = stored_hash.split("$", maxsplit=2)
            if scheme != "scrypt":
                return False
            salt = bytes.fromhex(salt_hex)
            expected = bytes.fromhex(expected_hex)
        except ValueError:
            return False

        candidate = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=self._N,
            r=self._R,
            p=self._P,
            dklen=self._DKLEN,
        )
        return hmac.compare_digest(candidate, expected)


class TokenService:
    """Émission et validation de tokens JWT HS256 (RFC 7519) sans dépendance fragile."""

    def __init__(self, secret_key: str, expire_minutes: int = 1440) -> None:
        if not secret_key.strip():
            raise ValueError("secret_key cannot be empty")
        if expire_minutes <= 0:
            raise ValueError("expire_minutes must be positive")
        self._secret = secret_key.encode("utf-8")
        self._expire_minutes = expire_minutes

    @staticmethod
    def _b64url_encode(raw: bytes) -> str:
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")

    @staticmethod
    def _b64url_decode(data: str) -> bytes:
        padding = "=" * (-len(data) % 4)
        return base64.urlsafe_b64decode(data + padding)

    def create_access_token(
        self,
        *,
        user_id: str,
        email: str,
        now: datetime | None = None,
    ) -> str:
        issued_at = now or datetime.now(timezone.utc)
        expires_at = issued_at + timedelta(minutes=self._expire_minutes)

        header = {"alg": "HS256", "typ": "JWT"}
        payload = {
            "sub": user_id,
            "email": email,
            "iat": int(issued_at.timestamp()),
            "exp": int(expires_at.timestamp()),
        }
        signing_input = (
            f"{self._b64url_encode(json.dumps(header, separators=(',', ':')).encode('utf-8'))}."
            f"{self._b64url_encode(json.dumps(payload, separators=(',', ':')).encode('utf-8'))}"
        )
        signature = hmac.new(
            self._secret,
            signing_input.encode("ascii"),
            hashlib.sha256,
        ).digest()
        return f"{signing_input}.{self._b64url_encode(signature)}"

    def decode_access_token(
        self,
        token: str,
        *,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        parts = token.strip().split(".")
        if len(parts) != 3:
            raise AuthenticationError("Malformed JWT token")

        header_b64, payload_b64, signature_b64 = parts
        signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
        expected_sig = hmac.new(self._secret, signing_input, hashlib.sha256).digest()
        try:
            provided_sig = self._b64url_decode(signature_b64)
        except Exception as exc:
            raise AuthenticationError("Invalid JWT signature encoding") from exc

        if not hmac.compare_digest(expected_sig, provided_sig):
            raise AuthenticationError("Invalid JWT signature")

        try:
            header = json.loads(self._b64url_decode(header_b64).decode("utf-8"))
            payload = json.loads(self._b64url_decode(payload_b64).decode("utf-8"))
        except Exception as exc:
            raise AuthenticationError("Invalid JWT payload") from exc

        if header.get("alg") != "HS256" or not isinstance(payload, dict):
            raise AuthenticationError("Unsupported JWT structure")

        exp = payload.get("exp")
        if not isinstance(exp, (int, float)):
            raise AuthenticationError("JWT missing expiration claim")

        current_ts = (now or datetime.now(timezone.utc)).timestamp()
        if current_ts >= float(exp):
            raise AuthenticationError("JWT token has expired")

        if not payload.get("sub"):
            raise AuthenticationError("JWT missing subject claim")
        return payload
