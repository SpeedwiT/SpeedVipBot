"""Symmetric encryption for secrets stored in the database (panel passwords, API keys, VPS passwords)."""

from __future__ import annotations

from cryptography.fernet import Fernet, InvalidToken


class Cipher:
    def __init__(self, key: str) -> None:
        self._fernet = Fernet(key.encode())

    def encrypt(self, plain: str) -> str:
        return self._fernet.encrypt(plain.encode()).decode()

    def decrypt(self, token: str | None) -> str:
        """Decrypt a value; returns "" for empty input. Raises ValueError if the key does not match."""
        if not token:
            return ""
        try:
            return self._fernet.decrypt(token.encode()).decode()
        except InvalidToken as exc:
            raise ValueError("cannot decrypt value: SECRET_KEY changed or data is corrupt") from exc

    @staticmethod
    def generate_key() -> str:
        return Fernet.generate_key().decode()
