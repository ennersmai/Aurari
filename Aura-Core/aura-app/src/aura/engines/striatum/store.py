"""P2-23: Striatum persistence in SurrealDB (tables in scripts/schema_behavior.surql).

Rows:

    striatum_channel:<sha256(name)[:32]>   one per channel
    striatum_shared:s<k>                   the shared matrix in ``striatum_shared_shards``
                                           rows, by situation hash (pair key >> 32) mod shards
    striatum_meta:model                    hash_bits, total update count, shared decay clock

Sparse weight format: each array is little-endian raw bytes, base64 encoded, in a
string field. A channel stores ``keys`` (int64) and ``dev``, ``ev``, ``grad2``,
``prior`` (float64): 40 bytes per feature, about 54 characters in base64. At the
``striatum_channel_max_features`` cap (2048) a channel row is about 110 KB; a
typical channel (a few hundred features) is 10 to 30 KB. The shared matrix
stores ``keys`` (int64), ``w``, ``grad2`` (float64): 24 bytes per pair, at the
``striatum_shared_max_pairs`` cap (65536) about 2.1 MB in total, split over the
shard rows. float64 is stored as is, so a reload gives bit-identical predictions.

Writes: per-row ``UPSERT`` with parameters and ``RecordID`` (``to_record_id``).
A single writer per process: every save (and :meth:`StriatumStore.update_and_save`)
runs under one ``asyncio.Lock``, and the rows to write are snapshotted
synchronously (no await) before the first write, so two turns updating at the
same time are applied one after the other and each row is written whole. Each
row carries a ``version`` (incremented on every change) for diagnostics.

If the stored ``hash_bits`` differs from the current setting, the stored weights
mean nothing in the new hash space; :meth:`load` starts empty and logs it.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import logging
from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Any

import numpy as np

from aura.clock import get_clock
from aura.config import settings
from aura.db.query_utils import extract_rows, to_record_id
from aura.engines.striatum.features import FeatureVector
from aura.engines.striatum.model import Channel, StriatumModel, UpdateResult

logger = logging.getLogger(__name__)

CHANNEL_TABLE = "striatum_channel"
SHARED_TABLE = "striatum_shared"
META_TABLE = "striatum_meta"


def _enc(arr: np.ndarray, dtype: str) -> str:
    return base64.b64encode(np.ascontiguousarray(arr, dtype=dtype).tobytes()).decode("ascii")


def _dec(text: str | None, dtype: str) -> np.ndarray:
    if not text:
        return np.zeros(0, dtype=dtype)
    return np.frombuffer(base64.b64decode(text), dtype=dtype).astype(dtype[1:], copy=True)


def channel_rid(name: str) -> Any:
    return to_record_id(f"{CHANNEL_TABLE}:{hashlib.sha256(name.encode('utf-8')).hexdigest()[:32]}")


def shared_rid(shard: int) -> Any:
    return to_record_id(f"{SHARED_TABLE}:s{shard}")


META_RID_STR = f"{META_TABLE}:model"


def _db(db: Any) -> Any:
    if db is not None:
        return db
    from aura.db.client import get_db_client

    return get_db_client()


def channel_row(ch: Channel, hash_bits: int, now: datetime) -> dict[str, Any]:
    return {
        "channel": ch.name,
        "keys": _enc(ch.keys, "<i8"),
        "dev": _enc(ch.dev, "<f8"),
        "ev": _enc(ch.ev, "<f8"),
        "grad2": _enc(ch.grad2, "<f8"),
        "prior": _enc(ch.prior, "<f8"),
        "desc_keys": _enc(ch.desc_keys, "<i8"),
        "desc_vals": _enc(ch.desc_vals, "<f8"),
        "desc_names": [ch.desc_names.get(int(k), "") for k in ch.desc_keys],
        "n_features": int(ch.keys.size),
        "n_updates": int(ch.n_updates),
        "version": int(ch.version),
        "hash_bits": int(hash_bits),
        "last_decay_at": ch.last_decay_at,
        "created_at": ch.created_at or now,
        "updated_at": now,
    }


def channel_from_row(row: Mapping[str, Any]) -> Channel:
    desc_keys = _dec(row.get("desc_keys"), "<i8")
    names = list(row.get("desc_names") or [])
    return Channel(
        name=str(row["channel"]),
        keys=_dec(row.get("keys"), "<i8"),
        dev=_dec(row.get("dev"), "<f8"),
        ev=_dec(row.get("ev"), "<f8"),
        grad2=_dec(row.get("grad2"), "<f8"),
        prior=_dec(row.get("prior"), "<f8"),
        desc_keys=desc_keys,
        desc_vals=_dec(row.get("desc_vals"), "<f8"),
        desc_names={int(k): (names[i] if i < len(names) else "") for i, k in enumerate(desc_keys)},
        n_updates=int(row.get("n_updates") or 0),
        version=int(row.get("version") or 0),
        last_decay_at=row.get("last_decay_at"),
        created_at=row.get("created_at"),
    )


class StriatumStore:
    """Loads and saves one :class:`StriatumModel`; the single writer of its rows."""

    def __init__(self, db: Any = None) -> None:
        self._db = db
        self._lock = asyncio.Lock()
        self._shared_version = 0

    @property
    def db(self) -> Any:
        return _db(self._db)

    async def load(self) -> StriatumModel:
        db = self.db
        bits = settings.striatum_hash_bits
        model = StriatumModel(hash_bits=bits)
        meta_rows = extract_rows(await db.query("SELECT * FROM $rid", {"rid": to_record_id(META_RID_STR)}))
        meta = meta_rows[0] if meta_rows else None
        if meta is not None and int(meta.get("hash_bits") or bits) != bits:
            logger.warning(
                "striatum: stored hash_bits %s differs from %s; starting with an empty model",
                meta.get("hash_bits"), bits,
            )
            return model
        if meta is not None:
            model.total_updates = int(meta.get("total_updates") or 0)
            model.shared.last_decay_at = meta.get("shared_last_decay_at")
            self._shared_version = int(meta.get("version") or 0)
        for row in extract_rows(await db.query(f"SELECT * FROM {CHANNEL_TABLE}")):
            if int(row.get("hash_bits") or bits) != bits:
                continue
            ch = channel_from_row(row)
            model.channels[ch.name] = ch
        shards = extract_rows(await db.query(f"SELECT * FROM {SHARED_TABLE}"))
        if shards:
            keys = np.concatenate([_dec(r.get("keys"), "<i8") for r in shards])
            w = np.concatenate([_dec(r.get("w"), "<f8") for r in shards])
            g2 = np.concatenate([_dec(r.get("grad2"), "<f8") for r in shards])
            order = np.argsort(keys, kind="stable")
            model.shared.keys, model.shared.w, model.shared.grad2 = keys[order], w[order], g2[order]
        model.dirty_channels.clear()
        model.shared_dirty = False
        model.removed_channels.clear()
        model.compile()
        return model

    def _snapshot(self, model: StriatumModel, now: datetime) -> list[tuple[str, Any, dict[str, Any] | None]]:
        """Rows to write, built synchronously; clears the dirty marks."""
        ops: list[tuple[str, Any, dict[str, Any] | None]] = []
        for name in sorted(model.dirty_channels):
            ch = model.channels.get(name)
            if ch is not None:
                ops.append(("upsert", channel_rid(name), channel_row(ch, model.hash_bits, now)))
        for name in sorted(model.removed_channels):
            ops.append(("delete", channel_rid(name), None))
        if model.shared_dirty:
            self._shared_version += 1
            n = settings.striatum_shared_shards
            sh = model.shared
            shard_of = (sh.keys >> 32) % n
            for k in range(n):
                m = shard_of == k
                ops.append(("upsert", shared_rid(k), {
                    "shard": k,
                    "keys": _enc(sh.keys[m], "<i8"),
                    "w": _enc(sh.w[m], "<f8"),
                    "grad2": _enc(sh.grad2[m], "<f8"),
                    "n_pairs": int(m.sum()),
                    "version": self._shared_version,
                    "updated_at": now,
                }))
            ops.append(("trim_shards", n, None))
        if ops:
            ops.append(("upsert", to_record_id(META_RID_STR), {
                "hash_bits": int(model.hash_bits),
                "total_updates": int(model.total_updates),
                "shared_last_decay_at": model.shared.last_decay_at,
                "version": self._shared_version,
                "updated_at": now,
            }))
        model.dirty_channels.clear()
        model.removed_channels.clear()
        model.shared_dirty = False
        return ops

    async def _write(self, ops: list[tuple[str, Any, dict[str, Any] | None]]) -> None:
        db = self.db
        for op, rid, data in ops:
            if op == "upsert":
                await db.query("UPSERT $rid CONTENT $data", {"rid": rid, "data": data})
            elif op == "delete":
                await db.query("DELETE $rid", {"rid": rid})
            elif op == "trim_shards":
                await db.query(f"DELETE {SHARED_TABLE} WHERE shard >= $n", {"n": rid})

    async def save(self, model: StriatumModel, now: datetime | None = None) -> int:
        """Write every changed row. Returns the number of row operations."""
        async with self._lock:
            ops = self._snapshot(model, now or get_clock().now())
            await self._write(ops)
            return len(ops)

    async def update_and_save(
        self,
        model: StriatumModel,
        items: Iterable[tuple[str, FeatureVector | Mapping[int, float], float, float]],
        now: datetime | None = None,
    ) -> list[UpdateResult]:
        """Apply one update batch, recompile the scoring index and save, all under the
        writer lock (concurrent batches run one after the other)."""
        async with self._lock:
            now = now or get_clock().now()
            results = model.update_batch(items, now=now)
            model.compile()
            await self._write(self._snapshot(model, now))
            return results


_store: StriatumStore | None = None
_model: StriatumModel | None = None


def get_store() -> StriatumStore:
    global _store
    if _store is None:
        _store = StriatumStore()
    return _store


def get_model() -> StriatumModel | None:
    """The model loaded on boot, or None (striatum_mode off or not loaded yet)."""
    return _model


async def load_on_boot(db: Any = None) -> StriatumModel | None:
    """Load the model when striatum_mode is not off. Never raises."""
    global _model, _store
    if settings.striatum_mode == "off":
        return None
    try:
        _store = StriatumStore(db)
        _model = await _store.load()
        logger.info(
            "striatum: loaded %d channels, %d shared pairs, %d updates",
            len(_model.channels), _model.shared.keys.size, _model.total_updates,
        )
    except Exception as exc:  # noqa: BLE001 - selection falls back to select_tools
        logger.warning("striatum: load failed, starting empty: %s", exc)
        _model = StriatumModel()
    return _model
