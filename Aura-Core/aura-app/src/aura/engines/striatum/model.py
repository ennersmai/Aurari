"""P2-23: Striatum model (online Bayesian logistic regression per channel).

Every tool or skill is a channel. A channel holds sparse per-feature arrays over
the situation space (P2-22 hashes); a shared sparse matrix over
(situation feature x descriptor feature) pairs lets a new channel inherit what
was learned about channels with similar descriptors. Pure numpy, no model call,
no permission logic (D13: this decides what is visible, never what is allowed).

The math, per channel ``c`` and situation vector ``x`` (hash -> value):

    mean_i  = prior_i + f_c * dev_i            prior: innate words, bias, else 0
    var_i   = prior_var - f_c * ev_i           ev: evidence, 0 <= ev < prior_var
    z_mean  = sum_i x_i mean_i + f_s * sum_ij x_i d_j S_ij / |d|
    z_var   = sum_i x_i^2 var_i                (features never seen: prior_var)
    p       = sigmoid(z_mean + thompson_scale * sqrt(z_var) * N(0, 1))

``f_c = 0.5 ** (age / half_life)`` is the decay toward the prior since the
channel was last materialised (``f_s`` the same for the shared matrix), applied
lazily so a channel that is never offered still fades. ``sample=False`` returns
the mean (deterministic, for tests and inspection).

Update with label ``y`` in [0, 1] and ``lr_scale`` (miss = 2, imagined = 0.5):

    p      = sigmoid(z_mean)
    g_i    = (p - y) x_i
    G_i   += g_i^2                              AdaGrad accumulator
    mean_i -= lr * lr_scale * g_i / sqrt(G0 + G_i) / |x|
    1/var_i += lr_scale * x_i^2 p (1 - p)       variance shrinks with evidence

and the shared pairs the same way with ``shared_lr`` and gradient
``(p - y) x_i d_j / |d|`` (step also divided by |x|). Means are clamped to +-weight_max, shared
weights to +-shared_weight_max, variance to [var_min, prior_var], z to +-z_clip;
non-finite inputs are dropped. Negative weights are allowed (NoGo).

Budgets (tested): scoring 300 channels under 1 ms once compiled (about 0.3 ms
measured for a 300-feature turn); one channel update about 1 ms (asserted under
3 ms: a 30-channel batch under 90 ms), run in the post-response chain, never on
the reply path. Compiling the scoring
index after an update batch is O(total weights) and runs lazily on the next
score or explicitly via :meth:`StriatumModel.compile` (call it off the reply
path, right after an update batch).

No ``datetime.now()``: time comes from the ``now`` argument or ``get_clock()``.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import numpy as np

from aura.clock import get_clock
from aura.config import settings
from aura.engines.striatum.features import ChannelDescriptor, FeatureVector, hash_name

_I64 = np.int64
_F64 = np.float64
_EMPTY_I = np.zeros(0, dtype=_I64)
_EMPTY_F = np.zeros(0, dtype=_F64)
_LOW32 = (1 << 32) - 1
_DAY_S = 86400.0
# A single update prunes the shared matrix only above 1.25x its cap (pruning sorts
# the whole matrix); update_batch always prunes back to the cap at the end.
_SHARED_PRUNE_SLACK = 1.25


def _ts(dt: datetime) -> float:
    return dt.timestamp()


def _decay_factor(age_s: float) -> float:
    if age_s <= 0.0:
        return 1.0
    return float(2.0 ** (-age_s / (settings.striatum_decay_half_life_days * _DAY_S)))


def _sigmoid(z: np.ndarray | float) -> Any:
    zc = np.clip(z, -settings.striatum_z_clip, settings.striatum_z_clip)
    return 1.0 / (1.0 + np.exp(-zc))


def as_arrays(x: FeatureVector | Mapping[int, float]) -> tuple[np.ndarray, np.ndarray]:
    """Sorted keys and values of a situation vector; non-finite values dropped,
    values clamped to +-1 (the featurizer only emits 1.0)."""
    values = x.values if isinstance(x, FeatureVector) else x
    if not values:
        return _EMPTY_I, _EMPTY_F
    k = np.fromiter(values.keys(), dtype=_I64, count=len(values))
    v = np.fromiter(values.values(), dtype=_F64, count=len(values))
    ok = np.isfinite(v) & (v != 0.0)
    if not ok.all():
        k, v = k[ok], v[ok]
    order = np.argsort(k, kind="stable")
    return k[order], np.clip(v[order], -1.0, 1.0)


@dataclass
class Channel:
    """Sparse weights of one channel. Arrays are aligned and sorted by ``keys``."""

    name: str
    keys: np.ndarray = field(default_factory=lambda: _EMPTY_I.copy())
    dev: np.ndarray = field(default_factory=lambda: _EMPTY_F.copy())    # mean - prior
    ev: np.ndarray = field(default_factory=lambda: _EMPTY_F.copy())     # prior_var - var
    grad2: np.ndarray = field(default_factory=lambda: _EMPTY_F.copy())  # AdaGrad sum
    prior: np.ndarray = field(default_factory=lambda: _EMPTY_F.copy())  # prior mean
    desc_keys: np.ndarray = field(default_factory=lambda: _EMPTY_I.copy())
    desc_vals: np.ndarray = field(default_factory=lambda: _EMPTY_F.copy())
    desc_names: dict[int, str] = field(default_factory=dict)
    n_updates: int = 0
    version: int = 0
    last_decay_at: datetime | None = None
    created_at: datetime | None = None

    @property
    def desc_norm(self) -> float:
        return float(np.sqrt(np.dot(self.desc_vals, self.desc_vals))) if self.desc_vals.size else 0.0

    def materialize_decay(self, now: datetime) -> None:
        """Apply the pending decay toward the prior and restart the decay clock."""
        if self.last_decay_at is not None:
            f = _decay_factor(_ts(now) - _ts(self.last_decay_at))
            if f < 1.0:
                self.dev *= f
                self.ev *= f
                self.grad2 *= f
        self.last_decay_at = now

    def positions(self, xk: np.ndarray) -> np.ndarray:
        """Insert missing keys (prior 0, no evidence) and return positions of ``xk``."""
        pos = np.searchsorted(self.keys, xk)
        found = pos < self.keys.size
        found[found] = self.keys[pos[found]] == xk[found]
        if not found.all():
            # xk is sorted and unique, so the missing keys merge in without a sort.
            at = pos[~found]
            self.keys = np.insert(self.keys, at, xk[~found])
            self.dev = np.insert(self.dev, at, 0.0)
            self.ev = np.insert(self.ev, at, 0.0)
            self.grad2 = np.insert(self.grad2, at, 0.0)
            self.prior = np.insert(self.prior, at, 0.0)
            pos = np.searchsorted(self.keys, xk)
        return pos

    def prune(self, keep: Iterable[int] = ()) -> int:
        """Keep at most ``striatum_channel_max_features``: drop the learned features
        closest to their prior (smallest |dev|, then smallest key). Innate features
        (prior != 0) and ``keep`` stay. Dropped features fall back to the prior."""
        cap = settings.striatum_channel_max_features
        n = self.keys.size
        if n <= cap:
            return 0
        protected = self.prior != 0.0
        keep_arr = np.fromiter(keep, dtype=_I64)
        if keep_arr.size:
            protected |= np.isin(self.keys, keep_arr)
        cand = np.flatnonzero(~protected)
        n_drop = min(n - cap, cand.size)
        if n_drop <= 0:
            return 0
        order = np.lexsort((self.keys[cand], np.abs(self.dev[cand])))
        mask = np.ones(n, dtype=bool)
        mask[cand[order[:n_drop]]] = False
        for name in ("keys", "dev", "ev", "grad2", "prior"):
            setattr(self, name, getattr(self, name)[mask])
        return int(n_drop)


@dataclass
class SharedMatrix:
    """Sparse (situation x descriptor) weights; pair key = sit_hash << 32 | desc_hash."""

    keys: np.ndarray = field(default_factory=lambda: _EMPTY_I.copy())
    w: np.ndarray = field(default_factory=lambda: _EMPTY_F.copy())
    grad2: np.ndarray = field(default_factory=lambda: _EMPTY_F.copy())
    last_decay_at: datetime | None = None

    def materialize_decay(self, now: datetime) -> None:
        if self.last_decay_at is not None:
            f = _decay_factor(_ts(now) - _ts(self.last_decay_at))
            if f < 1.0:
                self.w *= f
                self.grad2 *= f
        self.last_decay_at = now

    def positions(self, pk: np.ndarray) -> np.ndarray:
        pos = np.searchsorted(self.keys, pk)
        found = pos < self.keys.size
        found[found] = self.keys[pos[found]] == pk[found]
        if not found.all():
            at = pos[~found]  # pk is sorted and unique: merge without a sort
            self.keys = np.insert(self.keys, at, pk[~found])
            self.w = np.insert(self.w, at, 0.0)
            self.grad2 = np.insert(self.grad2, at, 0.0)
            pos = np.searchsorted(self.keys, pk)
        return pos

    def prune(self, slack: float = 1.0) -> int:
        """Back to ``striatum_shared_max_pairs`` once above ``slack`` times it: the
        smallest |w| go (ties: smallest key)."""
        cap = settings.striatum_shared_max_pairs
        n = self.keys.size
        if n <= cap * slack:
            return 0
        order = np.lexsort((self.keys, np.abs(self.w)))
        mask = np.ones(n, dtype=bool)
        mask[order[: n - cap]] = False
        self.keys, self.w, self.grad2 = self.keys[mask], self.w[mask], self.grad2[mask]
        return n - cap


@dataclass(frozen=True)
class ChannelScore:
    name: str
    p: float          # Thompson sample (or the mean when sample=False)
    p_mean: float     # sigmoid of the mean activation
    z_mean: float
    z_std: float
    n_updates: int


class ScoreBatch(Mapping[str, ChannelScore]):
    """Scores of many channels: arrays plus a read-only name -> ChannelScore mapping
    (entries are built on access, so scoring 300 channels stays cheap)."""

    def __init__(self, names, index, p, p_mean, z, std, n_updates) -> None:
        self.names, self._index = names, index
        self.p, self.p_mean, self.z_mean, self.z_std, self.n_updates = p, p_mean, z, std, n_updates

    def __getitem__(self, name: str) -> ChannelScore:
        i = self._index[name]
        return ChannelScore(
            name=name, p=float(self.p[i]), p_mean=float(self.p_mean[i]), z_mean=float(self.z_mean[i]),
            z_std=float(self.z_std[i]), n_updates=int(self.n_updates[i]),
        )

    def __iter__(self):
        return iter(self.names)

    def __len__(self) -> int:
        return len(self.names)


@dataclass(frozen=True)
class UpdateResult:
    name: str
    p_before: float
    label: float
    lr_scale: float
    new_features: int
    pruned: int


@dataclass
class _Compiled:
    names: list[str]
    index: dict[str, int]
    uk: np.ndarray      # unique feature keys over all channels
    off: np.ndarray     # entries of uk[i] are [off[i], off[i+1])
    chan: np.ndarray
    dev: np.ndarray
    ev: np.ndarray
    prior: np.ndarray
    last_ts: np.ndarray
    n_updates: np.ndarray
    dnorm: np.ndarray
    dvocab: np.ndarray
    d_chan: np.ndarray
    d_col: np.ndarray
    d_val: np.ndarray
    s_uk: np.ndarray    # shared: unique situation keys, CSR offsets, descriptor column, weight
    s_off: np.ndarray
    s_col: np.ndarray
    s_w: np.ndarray


def _csr(keys_sorted: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    uk, first = np.unique(keys_sorted, return_index=True)
    return uk, np.append(first, keys_sorted.size).astype(_I64)


def _gather(uk: np.ndarray, off: np.ndarray, xk: np.ndarray, xv: np.ndarray):
    """CSR entry indices of the query keys ``xk`` and x repeated to match."""
    if uk.size == 0 or xk.size == 0:
        return _EMPTY_I, _EMPTY_F
    i = np.minimum(np.searchsorted(uk, xk), uk.size - 1)
    hit = uk[i] == xk
    i = i[hit]
    lo = off[i]
    lengths = off[i + 1] - lo
    xv = xv[hit]
    total = int(lengths.sum())
    if total == 0:
        return _EMPTY_I, _EMPTY_F
    starts = np.repeat(lo - np.cumsum(lengths) + lengths, lengths)
    idx = np.arange(total, dtype=_I64) + starts
    return idx, np.repeat(xv, lengths)


class StriatumModel:
    """All channels plus the shared matrix. Synchronous and single-threaded: callers
    in asyncio need no lock for the math (no await inside); the store serialises
    saves."""

    def __init__(self, hash_bits: int | None = None, seed: int | None = None) -> None:
        self.hash_bits = settings.striatum_hash_bits if hash_bits is None else hash_bits
        self.channels: dict[str, Channel] = {}
        self.shared = SharedMatrix()
        self.total_updates = 0
        self.rng = np.random.default_rng(seed)
        self.dirty_channels: set[str] = set()
        self.shared_dirty = False
        self.removed_channels: set[str] = set()
        self._compiled: _Compiled | None = None

    # ------------------------------------------------------------------ channels

    def has_channel(self, name: str) -> bool:
        return name in self.channels

    def ensure_channel(
        self, name: str, descriptor: ChannelDescriptor | None = None, now: datetime | None = None
    ) -> Channel:
        """Create the channel with innate wiring, or refresh its descriptor when it changed.

        Innate wiring: prior mean ``striatum_innate_weight`` on the situation-space
        words of the descriptor and ``striatum_prior_bias`` on the bias feature,
        prior variance everywhere (high, so a new channel gets tried).
        """
        ch = self.channels.get(name)
        now = now or get_clock().now()
        if ch is None:
            ch = Channel(name=name, created_at=now, last_decay_at=now)
            self.channels[name] = ch
            self.removed_channels.discard(name)
            self._set_descriptor(ch, descriptor or ChannelDescriptor())
            self._touch(ch)
        elif descriptor is not None and not self._same_descriptor(ch, descriptor):
            self._set_descriptor(ch, descriptor)
            self._touch(ch)
        return ch

    def remove_channel(self, name: str) -> None:
        if self.channels.pop(name, None) is not None:
            self.dirty_channels.discard(name)
            self.removed_channels.add(name)
            self._compiled = None

    @staticmethod
    def _same_descriptor(ch: Channel, d: ChannelDescriptor) -> bool:
        k = np.array(sorted(d.features), dtype=_I64)
        return k.size == ch.desc_keys.size and bool(np.array_equal(k, ch.desc_keys))

    def _set_descriptor(self, ch: Channel, d: ChannelDescriptor) -> None:
        dk = sorted(d.features)
        ch.desc_keys = np.array(dk, dtype=_I64)
        ch.desc_vals = np.array([float(d.features[k]) for k in dk], dtype=_F64)
        ch.desc_names = {k: d.names.get(k, "") for k in dk}
        priors = {int(k): settings.striatum_innate_weight * float(v) for k, v in d.innate.items()}
        priors[hash_name("bias", self.hash_bits)] = settings.striatum_prior_bias
        # Old innate priors go back to 0; the learned deviation is kept.
        ch.prior[:] = 0.0
        pk = np.array(sorted(priors), dtype=_I64)
        pos = ch.positions(pk)
        ch.prior[pos] = np.array([priors[int(k)] for k in pk], dtype=_F64)

    def _touch(self, ch: Channel) -> None:
        ch.version += 1
        self.dirty_channels.add(ch.name)
        self._compiled = None

    # ------------------------------------------------------------------ scoring

    def compile(self) -> None:
        """Build the flat scoring index (sorted by feature key) over all channels."""
        names = sorted(self.channels)
        chs = [self.channels[n] for n in names]
        sizes = np.array([c.keys.size for c in chs], dtype=_I64)
        chan = np.repeat(np.arange(len(chs), dtype=_I64), sizes)
        cat = (lambda attr: np.concatenate([getattr(c, attr) for c in chs]) if chs else _EMPTY_F)
        keys = cat("keys").astype(_I64, copy=False) if chs else _EMPTY_I
        order = np.argsort(keys, kind="stable")
        dsizes = np.array([c.desc_keys.size for c in chs], dtype=_I64)
        dkeys = cat("desc_keys").astype(_I64, copy=False) if chs else _EMPTY_I
        dvocab = np.unique(dkeys)
        uk, off = _csr(keys[order])
        sh = self.shared
        col = np.searchsorted(dvocab, sh.keys & _LOW32)
        col_ok = col < dvocab.size
        col_ok[col_ok] = dvocab[col[col_ok]] == (sh.keys[col_ok] & _LOW32)
        s_uk, s_off = _csr(sh.keys[col_ok] >> 32)
        self._compiled = _Compiled(
            names=names,
            index={n: i for i, n in enumerate(names)},
            uk=uk,
            off=off,
            chan=chan[order],
            dev=cat("dev")[order],
            ev=cat("ev")[order],
            prior=cat("prior")[order],
            last_ts=np.array([_ts(c.last_decay_at) if c.last_decay_at else 0.0 for c in chs], dtype=_F64),
            n_updates=np.array([c.n_updates for c in chs], dtype=_I64),
            dnorm=np.array([c.desc_norm for c in chs], dtype=_F64),
            dvocab=dvocab,
            d_chan=np.repeat(np.arange(len(chs), dtype=_I64), dsizes),
            d_col=np.searchsorted(dvocab, dkeys),
            d_val=cat("desc_vals"),
            s_uk=s_uk,
            s_off=s_off,
            s_col=col[col_ok],
            s_w=sh.w[col_ok],
        )

    def _shared_activation(self, xk: np.ndarray, xv: np.ndarray, xnorm: float, now_ts: float) -> np.ndarray:
        """Shared contribution per compiled channel (already decayed and normalised)."""
        cp = self._compiled
        assert cp is not None
        out = np.zeros(len(cp.names), dtype=_F64)
        sh = self.shared
        if cp.s_uk.size == 0 or xnorm == 0.0:
            return out
        idx, xrep = _gather(cp.s_uk, cp.s_off, xk, xv)
        if idx.size == 0:
            return out
        t = np.bincount(cp.s_col[idx], weights=cp.s_w[idx] * xrep, minlength=cp.dvocab.size)
        raw = np.bincount(cp.d_chan, weights=cp.d_val * t[cp.d_col], minlength=len(cp.names))
        f = _decay_factor(now_ts - _ts(sh.last_decay_at)) if sh.last_decay_at else 1.0
        with np.errstate(divide="ignore", invalid="ignore"):
            out = np.where(cp.dnorm > 0, f * raw / cp.dnorm, 0.0)
        return out

    def _activations(self, x: FeatureVector | Mapping[int, float], now: datetime | None):
        if self._compiled is None:
            self.compile()
        cp = self._compiled
        assert cp is not None
        c = len(cp.names)
        xk, xv = as_arrays(x)
        x2 = float(np.dot(xv, xv))
        now_ts = _ts(now or get_clock().now())
        age = np.maximum(now_ts - cp.last_ts, 0.0)
        f = np.exp2(-age / (settings.striatum_decay_half_life_days * _DAY_S))
        idx, xrep = _gather(cp.uk, cp.off, xk, xv)
        ch = cp.chan[idx]
        prior_part = np.bincount(ch, weights=cp.prior[idx] * xrep, minlength=c)
        dev_part = np.bincount(ch, weights=cp.dev[idx] * xrep, minlength=c)
        ev_part = np.bincount(ch, weights=cp.ev[idx] * xrep * xrep, minlength=c)
        z = prior_part + f * dev_part + self._shared_activation(xk, xv, math.sqrt(x2), now_ts)
        var = settings.striatum_prior_var * x2 - f * ev_part
        var = np.maximum(var, settings.striatum_var_min * x2)
        zc = settings.striatum_z_clip
        z = np.clip(np.nan_to_num(z, nan=0.0, posinf=zc, neginf=-zc), -zc, zc)
        return cp, z, np.sqrt(np.nan_to_num(var, nan=0.0))

    def score(
        self,
        x: FeatureVector | Mapping[int, float],
        channels: Sequence[str] | None = None,
        *,
        sample: bool = True,
        rng: np.random.Generator | None = None,
        now: datetime | None = None,
    ) -> ScoreBatch:
        """Score channels (all known ones by default; unknown names are skipped).

        ``sample=True``: Thompson sample, one normal draw per channel on the
        activation (exact for a diagonal Gaussian). ``sample=False``: the mean,
        deterministic."""
        cp, z, std = self._activations(x, now)
        p_mean = _sigmoid(z)
        if sample:
            g = rng if rng is not None else self.rng
            zs = z + settings.striatum_thompson_scale * std * g.standard_normal(z.size)
            p = _sigmoid(zs)
        else:
            p = p_mean
        if channels is None:
            return ScoreBatch(cp.names, cp.index, p, p_mean, z, std, cp.n_updates)
        sel = np.array([cp.index[n] for n in channels if n in cp.index], dtype=_I64)
        names = [cp.names[i] for i in sel]
        return ScoreBatch(
            names, {n: k for k, n in enumerate(names)}, p[sel], p_mean[sel], z[sel], std[sel], cp.n_updates[sel]
        )

    def explain(
        self, name: str, x: FeatureVector | Mapping[int, float], n: int | None = None,
        now: datetime | None = None,
    ) -> list[tuple[int, float]]:
        """Top per-feature contributions ``x_i * mean_i`` (hash, value) of one channel."""
        ch = self.channels.get(name)
        if ch is None:
            return []
        xk, xv = as_arrays(x)
        now = now or get_clock().now()
        f = _decay_factor(_ts(now) - _ts(ch.last_decay_at)) if ch.last_decay_at else 1.0
        pos = np.searchsorted(ch.keys, xk)
        ok = pos < ch.keys.size
        ok[ok] = ch.keys[pos[ok]] == xk[ok]
        contrib = [
            (int(k), float(v * (ch.prior[p] + f * ch.dev[p])))
            for k, v, p, o in zip(xk, xv, pos, ok) if o
        ]
        contrib.sort(key=lambda t: (-abs(t[1]), t[0]))
        return contrib[: settings.striatum_trace_top if n is None else n]

    # ------------------------------------------------------------------ learning

    def _z_mean_one(self, ch: Channel, pos: np.ndarray, xk: np.ndarray, xv: np.ndarray, xnorm: float) -> float:
        z = float(np.dot(xv, ch.prior[pos] + ch.dev[pos]))
        if ch.desc_keys.size and xnorm > 0.0 and self.shared.keys.size:
            pk = (xk[:, None] << 32 | ch.desc_keys[None, :]).ravel()
            spos = np.searchsorted(self.shared.keys, pk)
            ok = spos < self.shared.keys.size
            ok[ok] = self.shared.keys[spos[ok]] == pk[ok]
            if ok.any():
                prod = (xv[:, None] * ch.desc_vals[None, :]).ravel()
                z += float(np.dot(prod[ok], self.shared.w[spos[ok]])) / ch.desc_norm
        zc = settings.striatum_z_clip
        return float(np.clip(z, -zc, zc)) if math.isfinite(z) else 0.0

    def update(
        self,
        name: str,
        x: FeatureVector | Mapping[int, float],
        label: float,
        lr_scale: float = 1.0,
        now: datetime | None = None,
        descriptor: ChannelDescriptor | None = None,
    ) -> UpdateResult | None:
        """One online step for one channel. Returns None (and changes nothing) for a
        non-finite label or lr_scale, an empty vector, or an unknown channel without
        a descriptor."""
        if not (math.isfinite(label) and math.isfinite(lr_scale)):
            return None
        y = min(max(float(label), 0.0), 1.0)
        scale = min(max(float(lr_scale), 0.0), settings.striatum_lr_scale_max)
        xk, xv = as_arrays(x)
        if xk.size == 0 or scale == 0.0:
            return None
        now = now or get_clock().now()
        ch = self.channels.get(name)
        if ch is None:
            if descriptor is None:
                return None
            ch = self.ensure_channel(name, descriptor, now)
        s = settings
        ch.materialize_decay(now)
        self.shared.materialize_decay(now)
        self.shared_dirty = True
        before = ch.keys.size
        pos = ch.positions(xk)
        new_features = ch.keys.size - before
        xnorm = float(np.sqrt(np.dot(xv, xv)))

        p = float(_sigmoid(self._z_mean_one(ch, pos, xk, xv, xnorm)))
        err = p - y

        # Per-channel weights: AdaGrad step on the mean, evidence shrinks variance.
        g = err * xv
        ch.grad2[pos] += g * g
        step = s.striatum_lr * scale * g / np.sqrt(s.striatum_adagrad_init + ch.grad2[pos]) / xnorm
        mean = np.clip(ch.prior[pos] + ch.dev[pos] - step, -s.striatum_weight_max, s.striatum_weight_max)
        ch.dev[pos] = mean - ch.prior[pos]
        var = s.striatum_prior_var - ch.ev[pos]
        precision = 1.0 / var + scale * xv * xv * p * (1.0 - p)
        var = np.clip(1.0 / precision, s.striatum_var_min, s.striatum_prior_var)
        ch.ev[pos] = s.striatum_prior_var - var

        # Shared matrix over (situation x descriptor) pairs.
        if ch.desc_keys.size and s.striatum_shared_lr > 0.0:
            sh = self.shared
            pk = (xk[:, None] << 32 | ch.desc_keys[None, :]).ravel()
            gs = err * (xv[:, None] * ch.desc_vals[None, :]).ravel() / ch.desc_norm
            spos = sh.positions(pk)
            sh.grad2[spos] += gs * gs
            sstep = s.striatum_shared_lr * scale * gs / np.sqrt(s.striatum_adagrad_init + sh.grad2[spos]) / xnorm
            sh.w[spos] = np.clip(sh.w[spos] - sstep, -s.striatum_shared_weight_max, s.striatum_shared_weight_max)
            sh.prune(slack=_SHARED_PRUNE_SLACK)

        pruned = ch.prune(keep=xk.tolist())
        for arr in (ch.dev, ch.ev, ch.grad2):
            np.nan_to_num(arr, copy=False, nan=0.0, posinf=0.0, neginf=0.0)
        ch.n_updates += 1
        self.total_updates += 1
        self._touch(ch)
        return UpdateResult(name, p, y, scale, int(new_features), int(pruned))

    def update_batch(
        self, items: Iterable[tuple[str, FeatureVector | Mapping[int, float], float, float]],
        now: datetime | None = None,
    ) -> list[UpdateResult]:
        """Apply ``(channel, x, label, lr_scale)`` items in order."""
        now = now or get_clock().now()
        out = []
        for name, x, label, lr_scale in items:
            r = self.update(name, x, label, lr_scale, now=now)
            if r is not None:
                out.append(r)
        if self.shared.prune():
            self.shared_dirty = True
        return out
