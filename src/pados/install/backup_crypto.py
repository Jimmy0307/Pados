# SPDX-License-Identifier: AGPL-3.0-only
"""The encrypted container of a backup set, format ``pados.encrypted-backup.v1`` (docs/operations/BACKUP_FORMAT.md).

``magic | header | key area A | key area B | chunks``. A random data key encrypts the content; the key area holds that
key wrapped by the owner's passphrase (Argon2id) and, if wanted, by a random recovery key. The content is cut into
chunks sealed with AES-256-GCM in the STREAM construction: the chunk number and a "last chunk" flag are in the nonce
and, with the hash of the header, in the associated data. A chunk that is changed, moved, dropped, added or taken from
another backup therefore fails, and so does a file that ends early.

The key area is not part of that associated data, so a passphrase can be changed without encrypting the content again.
It has its own seal under the data key, and two copies so that an interrupted change always leaves one usable copy.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import struct
import unicodedata
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any, BinaryIO

from cryptography.exceptions import InvalidTag, UnsupportedAlgorithm
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.argon2 import Argon2id
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from pados.install.backup_errors import BackupError

MAGIC = b"PADOSBK1"
FORMAT = "pados.encrypted-backup.v1"
CHUNK_BYTES = 1024 * 1024
KEY_AREA_BYTES = 8192
TAG_BYTES = 16
_KEY_BYTES = 32
_MAX_HEADER = 4096
_MAX_CHUNKS = 2**32
MIN_PASSPHRASE = 12
MAX_PASSPHRASE_BYTES = 1024
_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_BASE32 = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"
_CHECK_BYTES = 3


@dataclass(frozen=True)
class KdfCost:
    """Argon2id cost. The limits bound what a changed file can make this computer spend."""

    memory_kib: int = 256 * 1024
    iterations: int = 3
    lanes: int = 4

    def checked(self) -> KdfCost:
        values = (self.memory_kib, self.iterations, self.lanes)
        if any(type(value) is not int for value in values) or not (
                19 * 1024 <= self.memory_kib <= 1024 * 1024 and 1 <= self.iterations <= 10 and 1 <= self.lanes <= 16):
            raise BackupError("BACKUP_KDF_PARAMETERS_REFUSED")
        return self


@dataclass(frozen=True)
class Secret:
    """What the owner typed or stored. It never renders itself."""

    value: str
    recovery: bool = False

    def __repr__(self) -> str:
        return "Secret([REDACTED])"


@dataclass(frozen=True)
class Unlocked:
    data_key: bytes
    header: bytes  # magic, length and JSON: what every chunk is bound to
    chunk_bytes: int
    slots: tuple[dict[str, Any], ...]
    generation: int
    key_area_intact: bool  # both copies are present and equal
    opened_copy: int = 0  # which of the two copies opened

    def __repr__(self) -> str:
        return "Unlocked([REDACTED])"


def passphrase(value: str) -> Secret:
    if len(value) < MIN_PASSPHRASE:
        raise BackupError("PASSPHRASE_TOO_SHORT")
    if len(value.encode("utf-8")) > MAX_PASSPHRASE_BYTES:
        raise BackupError("PASSPHRASE_TOO_LONG")
    return Secret(value)


def new_recovery_key() -> str:
    """256 random bits and a check value, in groups of four that can be written on paper."""
    raw = secrets.token_bytes(_KEY_BYTES)
    text = base64.b32encode(raw + hashlib.sha256(raw).digest()[:_CHECK_BYTES]).decode("ascii")
    text = text.rstrip("=").translate(str.maketrans(_BASE32, _CROCKFORD))
    return "-".join(text[index:index + 4] for index in range(0, len(text), 4))


def recovery_secret(typed: str) -> Secret:
    """A recovery key as typed. A slip of the pen is reported as such, not as a wrong key."""
    text = "".join(character for character in typed.upper() if character.isalnum())
    text = text.translate(str.maketrans("ILO", "110"))
    if any(character not in _CROCKFORD for character in text):
        raise BackupError("RECOVERY_KEY_MISTYPED")
    text = text.translate(str.maketrans(_CROCKFORD, _BASE32))
    try:
        raw = base64.b32decode(text + "=" * (-len(text) % 8))
    except ValueError:
        raise BackupError("RECOVERY_KEY_MISTYPED") from None
    key, check = raw[:_KEY_BYTES], raw[_KEY_BYTES:]
    if len(key) != _KEY_BYTES or check != hashlib.sha256(key).digest()[:_CHECK_BYTES]:
        raise BackupError("RECOVERY_KEY_MISTYPED")
    return Secret(key.hex(), recovery=True)


def _hkdf(key: bytes, salt: bytes, purpose: bytes) -> bytes:
    return HKDF(algorithm=SHA256(), length=_KEY_BYTES, salt=salt, info=b"pados-backup-v1:" + purpose).derive(key)


def _wrapping_key(secret: Secret, slot: dict[str, Any]) -> bytes:
    salt = bytes.fromhex(slot["salt"])
    if secret.recovery:
        return _hkdf(bytes.fromhex(secret.value), salt, b"recovery")
    cost = KdfCost(slot["memory_kib"], slot["iterations"], slot["lanes"]).checked()
    typed = unicodedata.normalize("NFC", secret.value).encode("utf-8")
    try:
        return Argon2id(salt=salt, length=_KEY_BYTES, iterations=cost.iterations, lanes=cost.lanes,
                        memory_cost=cost.memory_kib).derive(typed)
    except UnsupportedAlgorithm:
        raise BackupError("BACKUP_ENCRYPTION_NOT_SUPPORTED") from None
    except MemoryError:
        raise BackupError("BACKUP_KDF_OUT_OF_MEMORY") from None


def _slot_binding(header: bytes, slot: dict[str, Any]) -> bytes:
    public = {key: value for key, value in slot.items() if key != "wrapped"}
    return hashlib.sha256(header).digest() + _canonical(public)


def _canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def _slot(secret: Secret, data_key: bytes, header: bytes, cost: KdfCost) -> dict[str, Any]:
    slot: dict[str, Any] = {"kind": "recovery" if secret.recovery else "passphrase", "salt": secrets.token_hex(16),
                            "nonce": secrets.token_hex(12)}
    if not secret.recovery:
        slot |= {"kdf": "argon2id", "memory_kib": cost.memory_kib, "iterations": cost.iterations, "lanes": cost.lanes}
    wrapped = AESGCM(_wrapping_key(secret, slot)).encrypt(bytes.fromhex(slot["nonce"]), data_key,
                                                          _slot_binding(header, slot))
    return {**slot, "wrapped": wrapped.hex()}


def _key_area(data_key: bytes, header: bytes, slots: tuple[dict[str, Any], ...], generation: int) -> bytes:
    body: dict[str, Any] = {"generation": generation, "slots": list(slots)}
    nonce = secrets.token_bytes(12)
    seal = AESGCM(_hkdf(data_key, b"", b"key-area")).encrypt(
        nonce, b"", hashlib.sha256(header).digest() + _canonical(body))
    text = _canonical({**body, "nonce": nonce.hex(), "seal": seal.hex()})
    if len(text) > KEY_AREA_BYTES:
        raise BackupError("BACKUP_FORMAT_INVALID")
    return text.ljust(KEY_AREA_BYTES, b"\0")


def begin(target: BinaryIO, owner: Secret, *, recovery: Secret | None = None,
          cost: KdfCost | None = None) -> Unlocked:
    """Write the header and both key areas of a new container."""
    description = _canonical({"format": FORMAT, "cipher": "AES-256-GCM-STREAM", "chunk_bytes": CHUNK_BYTES,
                              "key_area_bytes": KEY_AREA_BYTES, "salt": secrets.token_hex(32)})
    header = MAGIC + struct.pack(">I", len(description)) + description
    data_key, spend = secrets.token_bytes(_KEY_BYTES), (cost or KdfCost()).checked()
    slots = tuple(_slot(item, data_key, header, spend) for item in (owner, recovery) if item is not None)
    area = _key_area(data_key, header, slots, 1)
    target.write(header + area + area)
    return Unlocked(data_key, header, CHUNK_BYTES, slots, 1, True)


def is_container(head: bytes) -> bool:
    return head.startswith(MAGIC)


def _exactly(source: BinaryIO, size: int) -> bytes:
    data = source.read(size)
    if len(data) != size:
        raise BackupError("BACKUP_DAMAGED_OR_INCOMPLETE")
    return data


def _read_header(source: BinaryIO) -> tuple[bytes, dict[str, Any]]:
    start = _exactly(source, len(MAGIC) + 4)
    size = struct.unpack(">I", start[len(MAGIC):])[0]
    if not is_container(start) or not 0 < size <= _MAX_HEADER:
        raise BackupError("BACKUP_FORMAT_INVALID")
    text = _exactly(source, size)
    try:
        described = json.loads(text)
    except (ValueError, RecursionError):
        raise BackupError("BACKUP_FORMAT_INVALID") from None
    if not isinstance(described, dict) or described.get("format") != FORMAT:
        raise BackupError("BACKUP_FORMAT_NOT_SUPPORTED")
    if described.get("chunk_bytes") != CHUNK_BYTES or described.get("key_area_bytes") != KEY_AREA_BYTES:
        raise BackupError("BACKUP_FORMAT_INVALID")
    return start + text, described


def looks_complete(source: BinaryIO) -> bool:
    """Whether the header and a key area can be read, without any key. It does not prove that the content is intact."""
    try:
        source.seek(0)
        _read_header(source)
        return any(_parse_area(_exactly(source, KEY_AREA_BYTES)) is not None for _ in range(2))
    except (BackupError, OSError):
        return False


def _parse_area(raw: bytes) -> dict[str, Any] | None:
    text = raw.rstrip(b"\0")
    try:
        area = json.loads(text)
        slots, generation = area["slots"], area["generation"]
    except (ValueError, KeyError, TypeError, RecursionError):
        return None
    if type(generation) is not int or not isinstance(slots, list) or not 1 <= len(slots) <= 2:
        return None
    return area if _canonical(area) == text and all(isinstance(slot, dict) for slot in slots) else None


def _unwrap(area: dict[str, Any], secret: Secret, header: bytes) -> bytes | None:
    """The data key when this secret opens this copy; ``None`` when it does not. A cost beyond the limits is refused."""
    wanted = "recovery" if secret.recovery else "passphrase"
    body = {"generation": area["generation"], "slots": area["slots"]}
    for slot in area["slots"]:
        if slot.get("kind") != wanted:
            continue
        try:
            key = AESGCM(_wrapping_key(secret, slot)).decrypt(
                bytes.fromhex(slot["nonce"]), bytes.fromhex(slot["wrapped"]), _slot_binding(header, slot))
            AESGCM(_hkdf(key, b"", b"key-area")).decrypt(
                bytes.fromhex(area["nonce"]), bytes.fromhex(area["seal"]),
                hashlib.sha256(header).digest() + _canonical(body))
        except (InvalidTag, ValueError, KeyError, TypeError):
            continue
        return key
    return None


def unlock(source: BinaryIO, secret: Secret) -> Unlocked:
    """Open the container at the start of ``source`` and leave ``source`` at the first chunk."""
    header, described = _read_header(source)
    copies = [_exactly(source, KEY_AREA_BYTES) for _ in range(2)]
    found = [(number, _parse_area(copies[number])) for number in range(2) if number == 0 or copies[1] != copies[0]]
    areas = [(number, area) for number, area in found if area is not None]
    if not areas:
        raise BackupError("BACKUP_KEY_AREA_DAMAGED")
    if secret.recovery and not any(slot.get("kind") == "recovery" for _, area in areas for slot in area["slots"]):
        raise BackupError("BACKUP_HAS_NO_RECOVERY_KEY")
    too_costly = 0
    for number, area in sorted(areas, key=lambda item: int(item[1]["generation"]), reverse=True):
        try:
            key = _unwrap(area, secret, header)
        except BackupError:  # a damaged or changed cost in one copy must not hide the other copy
            too_costly += 1
            continue
        if key is not None:
            return Unlocked(key, header, int(described["chunk_bytes"]), tuple(area["slots"]), int(area["generation"]),
                            copies[0] == copies[1], number)
    raise BackupError("BACKUP_KDF_PARAMETERS_REFUSED" if too_costly == len(areas) else "BACKUP_KEY_REFUSED")


def rekey(target: BinaryIO, opened: Unlocked, new_passphrase: Secret, *, cost: KdfCost | None = None) -> None:
    """Replace the passphrase slot; a recovery key stays valid. One copy is safe on disk before the other changes."""
    kept = tuple(slot for slot in opened.slots if slot["kind"] == "recovery")
    slots = (_slot(new_passphrase, opened.data_key, opened.header, (cost or KdfCost()).checked()), *kept)
    area = _key_area(opened.data_key, opened.header, slots, opened.generation + 1)
    start = len(opened.header)
    # The copy that opened goes last, so that a good copy exists at every moment.
    for position in (1 - opened.opened_copy, opened.opened_copy):
        target.seek(start + position * KEY_AREA_BYTES)
        target.write(area)
        target.flush()
        os.fsync(target.fileno())


def _nonce(number: int, last: bool) -> bytes:
    if number >= _MAX_CHUNKS:
        raise BackupError("BACKUP_TOO_LARGE")
    return b"\0\0\0" + struct.pack(">Q", number) + (b"\1" if last else b"\0")


def _content_cipher(opened: Unlocked) -> tuple[AESGCM, bytes]:
    salt = hashlib.sha256(opened.header).digest()
    return AESGCM(_hkdf(opened.data_key, salt, b"content")), salt


class ChunkWriter:
    """Seals what is written. Only ``finish`` writes the last chunk: without it the container cannot be opened."""

    def __init__(self, target: BinaryIO, opened: Unlocked) -> None:
        self._target, self._size = target, opened.chunk_bytes
        self._cipher, self._bound = _content_cipher(opened)
        self._buffer = bytearray()
        self._number = 0

    def _seal(self, data: bytes, *, last: bool) -> None:
        nonce = _nonce(self._number, last)
        self._target.write(self._cipher.encrypt(nonce, data, self._bound + nonce))
        self._number += 1

    def write(self, data: bytes) -> None:
        self._buffer += data
        while len(self._buffer) > self._size:
            self._seal(bytes(self._buffer[:self._size]), last=False)
            del self._buffer[:self._size]

    def finish(self) -> None:
        self._seal(bytes(self._buffer), last=True)
        self._buffer.clear()


def chunks(source: BinaryIO, opened: Unlocked, on_chunk: Callable[[int], None] | None = None) -> Iterator[bytes]:
    """The content, one authenticated chunk at a time. It raises instead of ending early."""
    cipher, bound = _content_cipher(opened)
    sealed_size = opened.chunk_bytes + TAG_BYTES
    current, number = source.read(sealed_size), 0
    while True:
        following = source.read(sealed_size)
        nonce = _nonce(number, not following)
        try:
            data = cipher.decrypt(nonce, current, bound + nonce)
        except (InvalidTag, ValueError):
            raise BackupError("BACKUP_DAMAGED_OR_INCOMPLETE") from None
        yield data
        if on_chunk is not None:
            on_chunk(len(data))
        if not following:
            return
        current, number = following, number + 1
