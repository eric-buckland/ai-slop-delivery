"""Shared at-rest encryption helpers (Windows DPAPI, age, gpg)."""

from __future__ import annotations

import ctypes
import ctypes.wintypes
import subprocess


class CryptoError(RuntimeError):
    """Raised when encrypting or decrypting local data fails."""


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", ctypes.wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_ubyte)),
    ]


def _dpapi_protect(plaintext: bytes) -> bytes:
    if not hasattr(ctypes, "windll"):
        raise CryptoError("DPAPI backend is only available on Windows; use 'age' or 'gpg'.")
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    buf = ctypes.create_string_buffer(plaintext, len(plaintext))
    in_blob = _DATA_BLOB(len(plaintext), ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)))
    out_blob = _DATA_BLOB()
    if not crypt32.CryptProtectData(
        ctypes.byref(in_blob),
        "ai-slop-delivery",
        None,
        None,
        None,
        0,
        ctypes.byref(out_blob),
    ):
        raise CryptoError(f"CryptProtectData failed (error={ctypes.GetLastError()})")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


def _dpapi_unprotect(ciphertext: bytes) -> bytes:
    if not hasattr(ctypes, "windll"):
        raise CryptoError("DPAPI backend is only available on Windows; use 'age' or 'gpg'.")
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    buf = ctypes.create_string_buffer(ciphertext, len(ciphertext))
    in_blob = _DATA_BLOB(len(ciphertext), ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)))
    out_blob = _DATA_BLOB()
    if not crypt32.CryptUnprotectData(
        ctypes.byref(in_blob),
        None,
        None,
        None,
        None,
        0,
        ctypes.byref(out_blob),
    ):
        raise CryptoError(f"CryptUnprotectData failed (error={ctypes.GetLastError()})")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


def _run_crypto_cli(cmd: list[str], stdin_bytes: bytes) -> bytes:
    try:
        proc = subprocess.run(cmd, input=stdin_bytes, capture_output=True, check=True)
        return proc.stdout
    except FileNotFoundError as exc:
        raise CryptoError(f"Encryption tool '{cmd[0]}' not found on PATH.") from exc
    except subprocess.CalledProcessError as exc:
        stderr = exc.stderr.decode("utf-8", errors="replace").strip()
        raise CryptoError(f"'{cmd[0]}' failed: {stderr}") from exc


def encrypt_bytes(
    plaintext: bytes,
    backend: str = "dpapi",
    age_recipient: str = "",
    gpg_recipient: str = "",
) -> bytes:
    """Encrypt bytes using the configured backend ('dpapi', 'age', or 'gpg')."""
    b = backend.lower()
    if b == "dpapi":
        return _dpapi_protect(plaintext)
    if b == "age":
        if not age_recipient:
            raise CryptoError("vault.age_recipient must be set for 'age' backend.")
        return _run_crypto_cli(["age", "-r", age_recipient], plaintext)
    if b == "gpg":
        if not gpg_recipient:
            raise CryptoError("vault.gpg_recipient must be set for 'gpg' backend.")
        return _run_crypto_cli(
            ["gpg", "--batch", "--yes", "--encrypt", "-r", gpg_recipient],
            plaintext,
        )
    raise CryptoError(f"Unsupported encryption backend: {backend}")


def decrypt_bytes(
    ciphertext: bytes,
    backend: str = "dpapi",
    age_identity: str = "",
) -> bytes:
    """Decrypt bytes using the configured backend ('dpapi', 'age', or 'gpg')."""
    b = backend.lower()
    if b == "dpapi":
        return _dpapi_unprotect(ciphertext)
    if b == "age":
        if not age_identity:
            raise CryptoError("vault.age_identity must be set for 'age' backend.")
        return _run_crypto_cli(["age", "-d", "-i", age_identity], ciphertext)
    if b == "gpg":
        return _run_crypto_cli(["gpg", "--batch", "--yes", "--decrypt"], ciphertext)
    raise CryptoError(f"Unsupported encryption backend: {backend}")
