"""Envelope encryption with AES-256-GCM.

master key (env / KMS)  --wraps-->  per-tenant data key (DEK, stored wrapped in DB)
DEK  --encrypts-->  images and PII blobs (each with its own random nonce + AAD)

Blob format: b"v1" + nonce(12) + ciphertext+tag
"""

from __future__ import annotations

import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_VERSION = b"v1"
_WRAP_AAD = b"veriq:dek-wrap:v1"


class DecryptionError(Exception):
    pass


def _check_key(key: bytes) -> None:
    if len(key) != 32:
        raise ValueError("keys must be 32 bytes (AES-256)")


def new_wrapped_dek(master: bytes) -> bytes:
    _check_key(master)
    dek = AESGCM.generate_key(bit_length=256)
    nonce = os.urandom(12)
    return _VERSION + nonce + AESGCM(master).encrypt(nonce, dek, _WRAP_AAD)


def _unwrap(master: bytes, wrapped: bytes) -> bytes:
    _check_key(master)
    if not wrapped.startswith(_VERSION):
        raise DecryptionError("unknown key version")
    try:
        return AESGCM(master).decrypt(wrapped[2:14], wrapped[14:], _WRAP_AAD)
    except InvalidTag as e:
        raise DecryptionError("cannot unwrap data key") from e


def encrypt(master: bytes, wrapped_dek: bytes, plaintext: bytes, *, aad: bytes) -> bytes:
    dek = _unwrap(master, wrapped_dek)
    nonce = os.urandom(12)
    return _VERSION + nonce + AESGCM(dek).encrypt(nonce, plaintext, aad)


def decrypt(master: bytes, wrapped_dek: bytes, blob: bytes, *, aad: bytes) -> bytes:
    dek = _unwrap(master, wrapped_dek)
    if not blob.startswith(_VERSION):
        raise DecryptionError("unknown blob version")
    try:
        return AESGCM(dek).decrypt(blob[2:14], blob[14:], aad)
    except InvalidTag as e:
        raise DecryptionError("ciphertext failed authentication") from e
