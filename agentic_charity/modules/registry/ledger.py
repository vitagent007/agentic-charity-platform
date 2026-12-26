"""Signed append-only ledger. Anyone can recompute it from the public feed."""
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives import serialization
from sqlalchemy import select

from .models import LedgerEntry

GENESIS = "0" * 64
FORMAT = "agentic-charity-feed/1"


class LedgerError(ValueError):
    pass


def load_key(data_dir: str) -> Ed25519PrivateKey:
    path = Path(data_dir) / "ledger.key"
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        raw = Ed25519PrivateKey.generate().private_bytes(
            serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as handle:
                handle.write(raw)
        except FileExistsError:
            pass
    return Ed25519PrivateKey.from_private_bytes(path.read_bytes())


def public_hex(key: Ed25519PrivateKey) -> str:
    return key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()


def entry_hash(seq: int, type_: str, project_id: str, payload: dict, created_at: str, prev_hash: str) -> str:
    body = json.dumps({"seq": seq, "type": type_, "project_id": project_id, "payload": payload,
                       "created_at": created_at, "prev_hash": prev_hash},
                      sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(body.encode()).hexdigest()


def append(db, key, type_: str, project_id: str, payload: dict) -> LedgerEntry:
    # Unique seq and prev_hash make two concurrent writers fail instead of forking the ledger.
    last = db.scalar(select(LedgerEntry).order_by(LedgerEntry.seq.desc()).limit(1))
    seq, prev = (last.seq + 1, last.hash) if last else (1, GENESIS)
    created = datetime.now(timezone.utc).isoformat(timespec="seconds")
    digest = entry_hash(seq, type_, project_id, payload, created, prev)
    entry = LedgerEntry(seq=seq, type=type_, project_id=project_id, payload=payload, created_at=created,
                        prev_hash=prev, hash=digest, signature=key.sign(bytes.fromhex(digest)).hex())
    db.add(entry)
    db.flush()
    return entry


def as_dict(entry: LedgerEntry) -> dict:
    return {"seq": entry.seq, "type": entry.type, "project_id": entry.project_id, "payload": entry.payload,
            "created_at": entry.created_at, "prev_hash": entry.prev_hash, "hash": entry.hash,
            "signature": entry.signature, "tx_hash": entry.tx_hash, "attestation_uid": entry.attestation_uid}


def feed(db, key, org_name: str) -> dict:
    entries = db.scalars(select(LedgerEntry).order_by(LedgerEntry.seq))
    return {"format": FORMAT, "org_name": org_name, "public_key": public_hex(key),
            "entries": [as_dict(e) for e in entries]}


def verify(entries: list[dict], public_key: str) -> None:
    """Raises LedgerError at the first entry that breaks the chain or its signature."""
    key = Ed25519PublicKey.from_public_bytes(bytes.fromhex(public_key))
    prev = GENESIS
    for position, e in enumerate(entries, 1):
        expected = entry_hash(e["seq"], e["type"], e["project_id"], e["payload"], e["created_at"], e["prev_hash"])
        if e["seq"] != position or e["prev_hash"] != prev or e["hash"] != expected:
            raise LedgerError(f"Entry {position} does not match the chain")
        try:
            key.verify(bytes.fromhex(e["signature"]), bytes.fromhex(e["hash"]))
        except InvalidSignature:
            raise LedgerError(f"Entry {position} has an invalid signature") from None
        prev = e["hash"]
