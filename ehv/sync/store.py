import time
import json
import hmac
import hashlib
from collections import namedtuple
from threading import Lock
from .vclock import VectorClock


class PolicyUpdateRejected(Exception):
    """Raised when a policy update fails authentication or causal checks."""


def _canon_default(o):
    if isinstance(o, (set, frozenset)):
        return {"__set__": sorted(_canon(x) for x in o)}
    if isinstance(o, VectorClock):
        return {"__vc__": o.to_dict()}
    return {"__repr__": repr(o)}


def _canon(o):
    """Deterministic serialization used for digests, signatures, tie-breaks."""
    return json.dumps(o, sort_keys=True, default=_canon_default)


def _vc_key(vc):
    """Canonical form of a vector clock (zero components dropped)."""
    return tuple(sorted((k, v) for k, v in vc.clocks.items() if v))


class PolicyStore:
    """
    Pillar 1: CRDT-Based Policy Store (LWW-Element-Set)
    Simulates monotonic policy convergence across nodes.

    LEGACY / INSECURE: kept for the original experiments and benchmarks only.
    The engine's default store is `CausalPolicyStore`.

    WARNING (Threat T7): The LWW CRDT relies on physical timestamps
    (time.time()). In untrusted edge deployments, this is vulnerable to clock
    skew and NTP poisoning: any writer that can choose `ts` can override a
    stricter policy. Updates are not authenticated.

    The policy digest (get_hash) is cached and recomputed only after a
    mutation, so the PEP hot path compares digests in O(1). Values must be
    treated as immutable once stored (in-place mutation bypasses the cache).
    """
    def __init__(self, node_id="default"):
        self.node_id = node_id
        self._policies = {} # key -> (value, timestamp)
        self._lock = Lock()
        self._digest = None  # cached get_hash(); None = stale

    def update(self, key, value, ts=None):
        """Monotonic update via LWW (Last-Writer-Wins)"""
        with self._lock:
            ts = ts or time.time()
            if key in self._policies:
                _, existing_ts = self._policies[key]
                if ts <= existing_ts:
                    return existing_ts # Reject older update
            self._policies[key] = (value, ts)
            self._digest = None
            return ts

    def get(self, key):
        with self._lock:
            item = self._policies.get(key)
            return item[0] if item else None

    def get_all(self):
        with self._lock:
            return {k: v[0] for k, v in self._policies.items()}

    def get_raw_state(self):
        """Returns the internal state including timestamps for merging."""
        with self._lock:
            return dict(self._policies)

    def merge(self, other_store):
        """Join-semilattice merge operation (Least Upper Bound)."""
        other_state = other_store.get_raw_state()
        with self._lock:
            self._digest = None
            for key, (val, ts) in other_state.items():
                if key not in self._policies:
                    self._policies[key] = (val, ts)
                else:
                    _, existing_ts = self._policies[key]
                    if ts > existing_ts:
                        self._policies[key] = (val, ts)
                    elif ts == existing_ts:
                        # Tie-breaker (lexicographic sort on value str for determinism)
                        existing_val = self._policies[key][0]
                        if str(val) > str(existing_val):
                            self._policies[key] = (val, ts)

    def diverge(self, new_node_id):
        """Simulates a network partition by forking the state."""
        new_store = PolicyStore(node_id=new_node_id)
        with self._lock:
            new_store._policies = dict(self._policies)
        return new_store

    def has_converged(self, other_store):
        """Checks if two nodes have converged to the exact same state."""
        return self.get_hash() == other_store.get_hash()

    def conflicted_keys(self):
        """Keys whose value is an unresolved concurrent conflict (none for LWW)."""
        return set()

    def is_conflicted(self, key):
        return key in self.conflicted_keys()

    def _digest_payload(self):
        """Object hashed by get_hash(); called with the lock held."""
        return {k: v[0] for k, v in self._policies.items()}

    def _digest_locked(self):
        if self._digest is None:
            state_str = json.dumps(self._digest_payload(), sort_keys=True,
                                   default=_canon_default)
            self._digest = hashlib.sha256(state_str.encode()).hexdigest()
        return self._digest

    def get_hash(self):
        """Pillar 2: Policy Hash for Epoch Attestation (cached; O(1) when clean)."""
        with self._lock:
            return self._digest_locked()

    def snapshot(self):
        """Atomic (digest, {key: value}, conflicted_keys) for one PEP decision."""
        with self._lock:
            return (self._digest_locked(),
                    {k: v[0] for k, v in self._policies.items()},
                    self._conflicted_locked())

    def _conflicted_locked(self):
        return set()


# ------------------------------------------------------------------ causal
PolicyEntry = namedtuple("PolicyEntry", "value vclock issuer signature")

_MERGE_DIRECTIONS = ("auto", "min", "max", "intersection", "union")


def _is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _update_payload(key, value, issuer, vclock_dict):
    clean = {k: v for k, v in vclock_dict.items() if v}
    return _canon({"key": key, "value": value, "issuer": issuer,
                   "vclock": clean}).encode()


def _mac(secret, key, value, issuer, vclock_dict):
    """HMAC-SHA256 over the canonical update.

    STAND-IN for a real signature scheme: HMAC uses a symmetric key shared
    between issuer and verifier, so a verifier holding the key can also forge
    updates for that issuer, and it gives no non-repudiation. A deployment
    would use per-issuer Ed25519 (or similar) public-key signatures, which
    the Python standard library does not provide.
    """
    return hmac.new(secret, _update_payload(key, value, issuer, vclock_dict),
                    hashlib.sha256).hexdigest()


class SignedUpdate(namedtuple("SignedUpdate", "key value issuer vclock signature")):
    """An authenticated policy update. `vclock` is a {node: counter} dict."""


def sign_update(key, value, issuer, vclock, secret):
    vc = vclock.to_dict() if isinstance(vclock, VectorClock) else dict(vclock)
    return SignedUpdate(key, value, issuer, vc, _mac(secret, key, value, issuer, vc))


class PolicyIssuer:
    """An authorized policy author: holds its key and its causal context.

    sign() advances only this issuer's own vector-clock component; observe()
    merges a clock the issuer has seen (e.g. a store's vclock) so the next
    update is causally after it.
    """
    def __init__(self, issuer_id, secret, vclock=None):
        self.issuer_id = issuer_id
        self.secret = secret
        self.vclock = vclock.copy() if vclock else VectorClock()

    def observe(self, vclock):
        self.vclock = self.vclock.merge(vclock)

    def sign(self, key, value):
        self.vclock.increment(self.issuer_id)
        return sign_update(key, value, self.issuer_id, self.vclock.copy(), self.secret)


class CausalPolicyStore(PolicyStore):
    """
    Pillar 1 Upgrade: Causal Policy Store using Vector Clocks
    Mitigates clock skew and NTP hijacking (Threat T7) by enforcing causal ordering.

    State per key is a multi-value register: the antichain of entries
    (value, vector clock) not causally dominated by another entry. Merge is
    union followed by removing dominated entries, which is commutative,
    associative and idempotent. The value read for a key is the SAFETY MEET
    of its concurrent entries:
      - numbers: stricter value, `min` by default; per-key direction is set
        with `merge_directions={key: "min" | "max"}` (or a callable that is
        commutative and associative);
      - sets / frozensets (allow-lists): intersection (or "union" if
        configured; "intersection" also applies to lists if configured);
      - anything else: deterministic tie-break (smallest canonical form)
        AND the key is flagged conflicted (conflicted_keys()); the engine
        ESCALATEs any decision that reads a conflicted key.
    A causally later write always replaces earlier ones.

    Authentication (opt-in, `issuer_keys={issuer_id: secret}`):
      - remote updates must come through apply_signed() (or update() with
        issuer + signature); an update with an explicit vector clock but no
        valid signature is always rejected;
      - the issuer must be in the allow-list; the HMAC-SHA256 tag must verify
        (a stand-in for Ed25519 signatures; see _mac);
      - every non-zero vector-clock component must belong to an allow-listed
        issuer, and the issuer may advance only its own component: other
        components may not exceed what this store has accepted from them;
      - the clock must strictly dominate the last clock accepted from that
        issuer for that key, so replays and older versions are rejected
        (tracked per (issuer, key) so that a never-seen update for another
        key that arrives out of order is still applied);
      - merge() keeps only entries whose signatures verify.
    Local update() is allowed only if this node is itself an allow-listed
    issuer (its updates are then signed with its own key). Without
    `issuer_keys`, local writes and merges are unauthenticated (trusted,
    in-process simulation only), but forged remote clocks are still rejected.
    """
    def __init__(self, node_id="default", issuer_keys=None, merge_directions=None):
        super().__init__(node_id=node_id)
        self.vclock = VectorClock()
        self.issuer_keys = dict(issuer_keys) if issuer_keys is not None else None
        self.merge_directions = dict(merge_directions or {})
        for k, d in self.merge_directions.items():
            if not callable(d) and d not in _MERGE_DIRECTIONS:
                raise ValueError(f"merge direction for {k!r} must be one of "
                                 f"{_MERGE_DIRECTIONS} or a callable")
        self._entries = {}        # key -> [PolicyEntry] (antichain)
        self._conflicted = set()
        self._issuer_clock = {}   # issuer -> merged accepted VectorClock
        self._issuer_key_clock = {}  # (issuer, key) -> last accepted VectorClock

    # ----------------------------------------------------------- meet
    def _meet(self, key, values):
        """Returns (value, conflicted) for the concurrent `values` of `key`."""
        values = sorted(values, key=_canon)
        if len(values) == 1:
            return values[0], False
        d = self.merge_directions.get(key, "auto")
        if callable(d):
            out = values[0]
            for v in values[1:]:
                out = d(out, v)
            return out, False
        if all(_is_num(v) for v in values) and d in ("auto", "min", "max"):
            return (max(values) if d == "max" else min(values)), False
        setlike = all(isinstance(v, (set, frozenset)) for v in values)
        listlike = all(isinstance(v, (set, frozenset, list, tuple)) for v in values)
        if (setlike and d in ("auto", "intersection", "union")) or (
                listlike and d in ("intersection", "union")):
            acc = set(values[0])
            for v in values[1:]:
                acc = acc | set(v) if d == "union" else acc & set(v)
            if setlike:
                return (frozenset(acc) if all(isinstance(v, frozenset) for v in values)
                        else acc), False
            return sorted(acc, key=_canon), False
        return values[0], True   # deterministic tie-break; surface conflict

    def _refresh(self, key):
        entries = self._entries[key]
        vc = VectorClock()
        for e in entries:
            vc = vc.merge(e.vclock)
        value, conflicted = self._meet(key, [e.value for e in entries])
        self._policies[key] = (value, vc)
        if conflicted:
            self._conflicted.add(key)
        else:
            self._conflicted.discard(key)
        self._digest = None

    def _insert(self, key, entry):
        """Adds `entry` to key's antichain. Returns False if it was dominated."""
        cur = self._entries.get(key, [])
        ek, ev = _vc_key(entry.vclock), _canon(entry.value)
        for e in cur:
            if entry.vclock.happens_before(e.vclock):
                return False
            if _vc_key(e.vclock) == ek and _canon(e.value) == ev and e.issuer == entry.issuer:
                return False
        keep = [e for e in cur if not e.vclock.happens_before(entry.vclock)]
        keep.append(entry)
        keep.sort(key=lambda e: (_vc_key(e.vclock), _canon(e.value), str(e.issuer)))
        self._entries[key] = keep
        self._refresh(key)
        return True

    # ----------------------------------------------------- authentication
    def _seen(self, issuer):
        return self._issuer_clock.get(issuer, VectorClock()).clocks.get(issuer, 0)

    def _check_signature(self, key, value, issuer, vc_dict, signature):
        if self.issuer_keys is None:
            raise PolicyUpdateRejected(
                "no authorized issuers configured; remote updates are rejected")
        if issuer not in self.issuer_keys:
            raise PolicyUpdateRejected(f"unknown issuer {issuer!r}")
        expected = _mac(self.issuer_keys[issuer], key, value, issuer, vc_dict)
        if not isinstance(signature, str) or not hmac.compare_digest(expected, signature):
            raise PolicyUpdateRejected(f"bad signature from issuer {issuer!r}")
        for node, n in vc_dict.items():
            if n and node not in self.issuer_keys:
                raise PolicyUpdateRejected(
                    f"vector-clock component {node!r} is not an authorized issuer")

    def _check_components(self, issuer, vc_dict, seen):
        for node, n in vc_dict.items():
            if node != issuer and n > seen(node):
                raise PolicyUpdateRejected(
                    f"issuer {issuer!r} advanced component {node!r} beyond "
                    f"accepted history ({n} > {seen(node)})")

    def _accept_clock(self, issuer, vc, key):
        self._issuer_clock[issuer] = self._issuer_clock.get(issuer, VectorClock()).merge(vc)
        ik = (issuer, key)
        self._issuer_key_clock[ik] = self._issuer_key_clock.get(ik, VectorClock()).merge(vc)

    def apply_signed(self, upd):
        """Applies an authenticated update from an allow-listed issuer."""
        with self._lock:
            vc_dict = {k: v for k, v in dict(upd.vclock).items() if v}
            self._check_signature(upd.key, upd.value, upd.issuer, vc_dict, upd.signature)
            self._check_components(upd.issuer, vc_dict, self._seen)
            vc = VectorClock(vc_dict)
            last = self._issuer_key_clock.get((upd.issuer, upd.key), VectorClock())
            if not (last.happens_before(vc)
                    and vc_dict.get(upd.issuer, 0) > last.clocks.get(upd.issuer, 0)):
                raise PolicyUpdateRejected(
                    f"replay or older version from issuer {upd.issuer!r} for "
                    f"{upd.key!r}: clock {vc_dict} does not strictly dominate "
                    f"last accepted {last.to_dict()}")
            self._accept_clock(upd.issuer, vc, upd.key)
            self.vclock = self.vclock.merge(vc)
            self._insert(upd.key, PolicyEntry(upd.value, vc, upd.issuer, upd.signature))
            return vc.copy()

    # ------------------------------------------------------------ writes
    def update(self, key, value, vclock=None, *, issuer=None, signature=None):
        """Local write (vclock=None) or authenticated remote write.

        A local write increments this node's component, so it causally
        follows everything this store has seen and replaces the key's value.
        Passing `vclock` requires `issuer` and `signature` (see apply_signed);
        an unsigned update with a caller-chosen clock is rejected.
        """
        if vclock is not None:
            if isinstance(vclock, VectorClock):
                vc_dict = vclock.to_dict()
            elif isinstance(vclock, dict):
                vc_dict = dict(vclock)
            else:
                raise PolicyUpdateRejected(
                    f"CausalPolicyStore takes a vector clock, not {type(vclock).__name__} "
                    "(physical timestamps are only accepted by the legacy PolicyStore)")
            if issuer is None or signature is None:
                raise PolicyUpdateRejected(
                    "unsigned update with an explicit vector clock; use apply_signed()")
            return self.apply_signed(SignedUpdate(key, value, issuer, vc_dict, signature))
        with self._lock:
            sig = None
            if self.issuer_keys is not None:
                if self.node_id not in self.issuer_keys:
                    raise PolicyUpdateRejected(
                        f"node {self.node_id!r} is not an authorized issuer")
            self.vclock.increment(self.node_id)
            vc = self.vclock.copy()
            if self.issuer_keys is not None:
                sig = _mac(self.issuer_keys[self.node_id], key, value, self.node_id,
                           {k: v for k, v in vc.clocks.items() if v})
                self._accept_clock(self.node_id, vc, key)
            self._insert(key, PolicyEntry(value, vc, self.node_id, sig))
            return vc

    def get_entries(self):
        """{key: [PolicyEntry, ...]} (the concurrent entries per key)."""
        with self._lock:
            return {k: list(v) for k, v in self._entries.items()}

    def merge(self, other_store):
        """Join-semilattice merge: union of entries, dominated ones removed."""
        if isinstance(other_store, CausalPolicyStore):
            incoming = [(k, e) for k, es in other_store.get_entries().items() for e in es]
            other_vc = other_store.vclock.copy()
        else:
            incoming = [(k, PolicyEntry(v, vc, None, None))
                        for k, (v, vc) in other_store.get_raw_state().items()
                        if isinstance(vc, VectorClock)]
            other_vc = VectorClock()
        with self._lock:
            if self.issuer_keys is None:
                # Unauthenticated replication (trusted in-process simulation).
                self.vclock = self.vclock.merge(other_vc)
                for key, e in incoming:
                    self._insert(key, PolicyEntry(e.value, e.vclock.copy(), e.issuer, e.signature))
                return
            pending = []
            for key, e in incoming:
                vc_dict = {k: v for k, v in e.vclock.clocks.items() if v}
                try:
                    self._check_signature(key, e.value, e.issuer, vc_dict, e.signature)
                except PolicyUpdateRejected:
                    continue  # unsigned / forged / unknown issuer: dropped
                pending.append((key, e, vc_dict))
            # Accept to a fixpoint: an entry may depend only on components
            # this store accepted before or on entries accepted from this
            # batch (rejected entries never raise the bound).
            progress = True
            while pending and progress:
                progress, rest = False, []
                for key, e, vc_dict in pending:
                    try:
                        self._check_components(e.issuer, vc_dict, self._seen)
                    except PolicyUpdateRejected:
                        rest.append((key, e, vc_dict))
                        continue
                    vc = VectorClock(vc_dict)
                    self._accept_clock(e.issuer, vc, key)
                    self.vclock = self.vclock.merge(vc)
                    self._insert(key, PolicyEntry(e.value, vc, e.issuer, e.signature))
                    progress = True
                pending = rest

    def diverge(self, new_node_id):
        """Simulates a network partition by forking the state."""
        new_store = CausalPolicyStore(node_id=new_node_id, issuer_keys=self.issuer_keys,
                                      merge_directions=self.merge_directions)
        with self._lock:
            new_store._policies = {k: (v[0], v[1].copy()) for k, v in self._policies.items()}
            new_store._entries = {k: [e._replace(vclock=e.vclock.copy()) for e in es]
                                  for k, es in self._entries.items()}
            new_store._conflicted = set(self._conflicted)
            new_store._issuer_clock = {k: v.copy() for k, v in self._issuer_clock.items()}
            new_store._issuer_key_clock = {k: v.copy() for k, v in self._issuer_key_clock.items()}
            new_store.vclock = self.vclock.copy()
        return new_store

    # ------------------------------------------------------------- reads
    def conflicted_keys(self):
        with self._lock:
            return set(self._conflicted)

    def _conflicted_locked(self):
        return set(self._conflicted)

    def _digest_payload(self):
        """Values AND per-entry vector clocks (and issuers), canonically ordered."""
        return {k: [[_canon(e.value), list(_vc_key(e.vclock)), e.issuer] for e in es]
                for k, es in self._entries.items()}


# Singleton for the runtime's primary node. Causal by default; the LWW
# PolicyStore is legacy and must be injected explicitly.
global_policy_store = CausalPolicyStore(node_id="primary")
