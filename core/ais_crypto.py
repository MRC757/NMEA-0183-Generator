"""
core/ais_crypto.py
Cryptography for USCG Encrypted AIS (EAIS), per the EAIS Interface Design
Description v5.4 (8 May 2017, Distribution A):

    * AES-128 in Electronic Code Book (ECB) mode for STEDS payloads
      (no IV; the payload is zero-padded by the message layout to a multiple
      of 128 bits, so no cipher padding is added)
    * 16-bit CRC: the "reflected table driven" HDLC/PPP FCS of RFC 1662
      (polynomial 0x1021, seed 0xFFFF, final XOR 0xFFFF), with the two
      output bytes swapped, computed after encryption

No key identifier is transmitted with STEDS traffic: a receiver tries the
keys it holds. Uses the ``cryptography`` library (OpenSSL-backed).
"""

from __future__ import annotations

import os

try:
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    HAS_CRYPTO = True
except ImportError:          # pragma: no cover - bundled in builds
    HAS_CRYPTO = False

CIPHER_NAME = "AES-128-ECB"
KEY_BYTES = 16
KEY_HEX_CHARS = 2 * KEY_BYTES
BLOCK_BITS = 128

# Default test key (never use test keys operationally, or real keys here)
TEST_KEY_HEX = "0123456789ABCDEF0123456789ABCDEF"

# The IDD says the reflected CRC's lower and upper bytes are swapped. If a
# receiver rejects every message even with the right key, this is the first
# thing to try changing.
CRC_SWAP_BYTES = True


# ---------------------------------------------------------------------------
# Keys
# ---------------------------------------------------------------------------

def clean_hex(key_hex: str) -> str:
    return "".join((key_hex or "").split()).upper()


def key_error(key_hex: str) -> str:
    """'' if the key is a usable AES-128 key, else a message saying what's wrong."""
    k = clean_hex(key_hex)
    if not k:
        return "Key is empty."
    try:
        bytes.fromhex(k)
    except ValueError:
        return "Key must contain only hex digits 0-9 and A-F."
    if len(k) == 64:
        return "EAIS uses AES-128 only: this is a 64-character (AES-256) key; use 32 hex characters."
    if len(k) != KEY_HEX_CHARS:
        return f"Key is {len(k)} hex characters; EAIS AES-128 keys are 32."
    return ""


def random_key_hex() -> str:
    return os.urandom(KEY_BYTES).hex().upper()


def ascii_to_hex(text: str) -> str:
    return text.encode("utf-8", errors="replace").hex().upper()


def hex_to_ascii(key_hex: str) -> str:
    """Printable ASCII for a key, or '' if it isn't plain text."""
    try:
        text = bytes.fromhex(clean_hex(key_hex)).decode("ascii")
    except (ValueError, UnicodeDecodeError):
        return ""
    return text if text.isprintable() else ""


# ---------------------------------------------------------------------------
# Bits <-> bytes
# ---------------------------------------------------------------------------

def bits_to_bytes(bits: str) -> bytes:
    """Bit string (first bit = MSB of the first byte) -> bytes, zero-padded."""
    bits = bits + "0" * ((-len(bits)) % 8)
    return bytes(int(bits[i:i + 8], 2) for i in range(0, len(bits), 8))


def bytes_to_bits(data: bytes) -> str:
    return "".join(format(b, "08b") for b in data)


# ---------------------------------------------------------------------------
# AES-128-ECB
# ---------------------------------------------------------------------------

def _key(key_hex: str) -> bytes:
    if not HAS_CRYPTO:
        raise RuntimeError("The 'cryptography' library is not installed.")
    err = key_error(key_hex)
    if err:
        raise ValueError(err)
    return bytes.fromhex(clean_hex(key_hex))


def _check_blocks(bits: str) -> None:
    if not bits or len(bits) % BLOCK_BITS:
        raise ValueError(f"EAIS encrypts whole 128-bit blocks; got {len(bits)} bits.")


def encrypt_bits(bits: str, key_hex: str) -> str:
    """Plaintext bits (a multiple of 128) -> ciphertext bits, AES-128-ECB."""
    _check_blocks(bits)
    enc = Cipher(algorithms.AES(_key(key_hex)), modes.ECB()).encryptor()
    return bytes_to_bits(enc.update(bits_to_bytes(bits)) + enc.finalize())


def decrypt_bits(bits: str, key_hex: str) -> str:
    """Ciphertext bits (a multiple of 128) -> plaintext bits, AES-128-ECB."""
    _check_blocks(bits)
    dec = Cipher(algorithms.AES(_key(key_hex)), modes.ECB()).decryptor()
    return bytes_to_bits(dec.update(bits_to_bytes(bits)) + dec.finalize())


# ---------------------------------------------------------------------------
# CRC-16 (RFC 1662 FCS-16)
# ---------------------------------------------------------------------------

def _make_table():
    table = []
    for b in range(256):
        v = b
        for _ in range(8):
            v = (v >> 1) ^ 0x8408 if v & 1 else v >> 1   # 0x8408 = 0x1021 reflected
        table.append(v)
    return table


_FCS_TABLE = _make_table()


def fcs16(data: bytes) -> int:
    """RFC 1662 Appendix C.2 FCS-16 (= CRC-16/X-25; '123456789' -> 0x906E)."""
    fcs = 0xFFFF
    for b in data:
        fcs = (fcs >> 8) ^ _FCS_TABLE[(fcs ^ b) & 0xFF]
    return fcs ^ 0xFFFF


def eais_crc(bits: str) -> int:
    """The EAIS 16-bit checksum of a bit string (whole bytes expected)."""
    crc = fcs16(bits_to_bytes(bits))
    if CRC_SWAP_BYTES:
        crc = ((crc & 0xFF) << 8) | (crc >> 8)
    return crc


def crc_ok(bits: str, crc: int) -> bool:
    return eais_crc(bits) == crc
