"""Regression tests for verified safety bugs (one section per bug).

Each test reproduced its bug before the fix.
"""
import itertools

import pytest

from ehv.compiler.engine import EHVEngine, GovernanceError
from ehv.compiler.gbom import GBOMLog
from ehv.enclave.enclave import Enclave
from ehv.gcd.dfa import GrammarRule, build_dfa_from_rules
from ehv.gcd.grammar import build_clinical_dosage_dfa
from ehv.gcd import masker as masker_mod
from ehv.gcd.masker import mask_logits
from ehv.sync import store as store_mod
from ehv.sync.store import CausalPolicyStore, PolicyStore
from ehv.sync.vclock import VectorClock

# Looked up lazily so each test fails on its own (not at collection) pre-fix.
IncrementalMasker = getattr(masker_mod, "IncrementalMasker", None)
PolicyIssuer = getattr(store_mod, "PolicyIssuer", None)
PolicyUpdateRejected = getattr(store_mod, "PolicyUpdateRejected", AssertionError)


# ---------------------------------------------------------------- bug 1: DFA
PAY_EXPORT = [GrammarRule("S", ["pay", "acme", "100"]),
              GrammarRule("S", ["export", "internal", "csv"])]


def test_dfa_no_overgeneration_across_rules():
    dfa = build_dfa_from_rules(PAY_EXPORT)
    assert dfa.accepts(["pay", "acme", "100"])
    assert dfa.accepts(["export", "internal", "csv"])
    assert not dfa.accepts(["pay", "internal", "csv"])
    assert not dfa.accepts(["export", "acme", "100"])


def test_dfa_language_is_exactly_union_of_rules():
    rules = PAY_EXPORT + [GrammarRule("S", ["pay", "acme"]),
                          GrammarRule("S", ["pay", "globex", "100", "now"])]
    dfa = build_dfa_from_rules(rules)
    lang = {tuple(r.production) for r in rules}
    alphabet = sorted(dfa.alphabet)
    for n in range(0, 5):
        for seq in itertools.product(alphabet, repeat=n):
            assert dfa.accepts(list(seq)) == (seq in lang), seq


def test_dfa_allowed_tokens_follow_prefix():
    dfa = build_dfa_from_rules(PAY_EXPORT)
    s = dfa.transition(dfa.start, "pay")
    assert dfa.allowed_tokens(s) == {"acme"}
    masked = mask_logits({"acme": 1.0, "internal": 2.0}, ["pay"], dfa)
    assert masked["internal"] == -float("inf") and masked["acme"] == 1.0


def test_incremental_masker_matches_prefix_masker():
    dfa = build_clinical_dosage_dfa(max_dose=0.75)
    logits = {t: 1.0 for t in dfa.alphabet}
    m = IncrementalMasker(dfa)
    prefix = []
    for tok in ["administer", "0.75", "Vincristine", "IV"]:
        assert m.mask(logits) == mask_logits(logits, prefix, dfa)
        assert m.advance(tok)
        prefix.append(tok)
    assert m.is_complete()
    m.reset()
    assert m.advance("administer")
    assert not m.advance("2.0")          # above the cap: dead
    assert all(v == -float("inf") for v in m.mask(logits).values())


# ------------------------------------------------------- bug 2: safety meet
def _concurrent_caps():
    a = CausalPolicyStore(node_id="A")
    b = CausalPolicyStore(node_id="B")
    a.update("limit", 0.75)
    b.update("limit", 1.5)
    return a, b


def test_concurrent_caps_merge_to_stricter_in_either_order():
    a, b = _concurrent_caps()
    a.merge(b)
    b.merge(a)
    assert a.get("limit") == 0.75 and b.get("limit") == 0.75
    a2, b2 = _concurrent_caps()
    b2.merge(a2)
    a2.merge(b2)
    assert a2.get("limit") == 0.75 and b2.get("limit") == 0.75
    assert a.get_hash() == b.get_hash() == a2.get_hash() == b2.get_hash()


def test_concurrent_merge_direction_configurable():
    a = CausalPolicyStore(node_id="A", merge_directions={"min_age": "max"})
    b = CausalPolicyStore(node_id="B", merge_directions={"min_age": "max"})
    a.update("min_age", 18)
    b.update("min_age", 21)
    a.merge(b)
    assert a.get("min_age") == 21


def test_concurrent_allow_lists_intersect():
    a = CausalPolicyStore(node_id="A")
    b = CausalPolicyStore(node_id="B")
    a.update("tools", frozenset({"lookup", "prescribe", "export"}))
    b.update("tools", frozenset({"lookup", "prescribe"}))
    a.merge(b)
    assert a.get("tools") == frozenset({"lookup", "prescribe"})
    assert not a.conflicted_keys()


def test_concurrent_opaque_values_tie_break_and_flag_conflict():
    a = CausalPolicyStore(node_id="A")
    b = CausalPolicyStore(node_id="B")
    a.update("mode", "strict")
    b.update("mode", "lenient")
    a.merge(b)
    b.merge(a)
    assert a.get("mode") == b.get("mode")
    assert a.conflicted_keys() == {"mode"} and b.is_conflicted("mode")
    a.update("mode", "strict")           # causally later write resolves it
    assert not a.conflicted_keys()


def test_meet_merge_is_associative_with_causal_chains():
    # a: 0.5 @ {A1}; c: 1.0 @ {A1,C1} (after a); b: 2.0 @ {B1} (concurrent)
    a = CausalPolicyStore(node_id="A")
    a.update("limit", 0.5)
    c = a.diverge("C")
    c.update("limit", 1.0)
    b = CausalPolicyStore(node_id="B")
    b.update("limit", 2.0)
    left = a.diverge("L")
    left.merge(b)
    left.merge(c)
    right = a.diverge("R")
    cb = c.diverge("CB")
    cb.merge(b)
    right.merge(cb)
    assert left.get("limit") == right.get("limit") == 1.0
    assert left.get_hash() == right.get_hash()


def test_conflicted_key_escalates_at_pep():
    a = CausalPolicyStore(node_id="A")
    b = CausalPolicyStore(node_id="B")
    a.update("route", "IV")
    b.update("route", "oral")
    a.merge(b)
    enclave = Enclave(memory_name="test_conflict_mem", simulate_latency=False)
    gbom = GBOMLog()
    engine = EHVEngine(epoch_duration=60, policy_store=a, enclave=enclave, gbom_log=gbom)
    executed = []
    try:
        @engine.enforce(lambda p, r: p.get("route") == r)
        def give(route):
            executed.append(route)

        with pytest.raises(GovernanceError, match="conflict"):
            give(a.get("route"))
        assert executed == []
        assert gbom.entries[-1].enforcement_result == "ESCALATE"
    finally:
        enclave.cleanup()


# ------------------------------------------- bug 3: authenticated updates
KEYS = {"hq": b"hq-key-0123456789", "regional": b"regional-key-987654"}


def _auth_store():
    s = CausalPolicyStore(node_id="edge", issuer_keys=KEYS)
    hq = PolicyIssuer("hq", KEYS["hq"])
    s.apply_signed(hq.sign("limit", 0.75))
    return s, hq


def test_forged_vector_clock_cannot_replace_cap():
    s, _ = _auth_store()
    with pytest.raises(PolicyUpdateRejected):
        s.update("limit", 1.5, vclock=VectorClock({"attacker": 99}))
    assert s.get("limit") == 0.75
    legacy = CausalPolicyStore(node_id="edge")       # no issuers configured
    legacy.update("limit", 0.75)
    with pytest.raises(PolicyUpdateRejected):
        legacy.update("limit", 1.5, vclock=VectorClock({"attacker": 99}))
    assert legacy.get("limit") == 0.75


def test_unknown_issuer_rejected():
    s, _ = _auth_store()
    mallory = PolicyIssuer("mallory", b"mallory-key")
    with pytest.raises(PolicyUpdateRejected, match="issuer"):
        s.apply_signed(mallory.sign("limit", 1.5))
    assert s.get("limit") == 0.75


def test_bad_signature_rejected():
    s, _ = _auth_store()
    fake_hq = PolicyIssuer("hq", b"wrong-key")
    fake_hq.vclock = VectorClock({"hq": 5})
    with pytest.raises(PolicyUpdateRejected, match="signature"):
        s.apply_signed(fake_hq.sign("limit", 1.5))
    assert s.get("limit") == 0.75


def test_replay_of_old_signed_update_rejected():
    s = CausalPolicyStore(node_id="edge", issuer_keys=KEYS)
    hq = PolicyIssuer("hq", KEYS["hq"])
    old = hq.sign("limit", 1.5)
    s.apply_signed(old)
    s.apply_signed(hq.sign("limit", 0.75))
    with pytest.raises(PolicyUpdateRejected, match="replay|dominate"):
        s.apply_signed(old)
    assert s.get("limit") == 0.75
    with pytest.raises(PolicyUpdateRejected):
        s.apply_signed(old)


def test_issuer_cannot_advance_other_components():
    s, _ = _auth_store()
    reg = PolicyIssuer("regional", KEYS["regional"])
    reg.vclock = VectorClock({"hq": 50})       # claims unseen hq progress
    with pytest.raises(PolicyUpdateRejected, match="component"):
        s.apply_signed(reg.sign("limit", 1.5))
    assert s.get("limit") == 0.75


def test_signed_causally_later_update_accepted():
    s, hq = _auth_store()
    hq.observe(s.vclock)
    s.apply_signed(hq.sign("limit", 0.5))
    assert s.get("limit") == 0.5
    reg = PolicyIssuer("regional", KEYS["regional"])
    s.apply_signed(reg.sign("limit", 1.5))     # concurrent: meet keeps 0.5
    assert s.get("limit") == 0.5


def test_authenticated_merge_drops_forged_entries():
    s, _ = _auth_store()
    rogue = CausalPolicyStore(node_id="attacker")
    rogue.update("limit", 1.5)
    rogue._policies["limit"] = (1.5, VectorClock({"attacker": 99}))
    s.merge(rogue)
    assert s.get("limit") == 0.75


# ----------------------------------------------- bug 4: default causal store
def test_engine_default_store_is_causal():
    engine = EHVEngine(enclave=Enclave(memory_name="test_default_store",
                                       simulate_latency=False))
    try:
        assert isinstance(engine.policy_store, CausalPolicyStore)
        assert isinstance(store_mod.global_policy_store, CausalPolicyStore)
    finally:
        engine.enclave.cleanup()


# ------------------------------------------------------ bug 5: fail-closed
def test_fail_closed_until_connectivity_restored():
    store = CausalPolicyStore(node_id="t5")
    store.update("limit", 10.0)
    enclave = Enclave(memory_name="test_fail_closed", simulate_latency=False)
    gbom = GBOMLog()
    engine = EHVEngine(epoch_duration=60, policy_store=store, enclave=enclave, gbom_log=gbom)
    try:
        @engine.enforce(lambda p, dose: dose <= p.get("limit", 0))
        def prescribe(dose):
            return "ok"

        assert prescribe(1.0) == "ok"
        engine.invalidate_epoch()
        with pytest.raises(GovernanceError, match="fail-closed"):
            prescribe(1.0)
        engine._last_attestation -= 3600          # epoch expires during partition
        with pytest.raises(GovernanceError, match="fail-closed"):
            prescribe(1.0)
        engine.emergency_epoch_reset()            # cannot re-attest while partitioned
        with pytest.raises(GovernanceError, match="fail-closed"):
            prescribe(1.0)
        assert gbom.entries[-1].enforcement_result == "DENY"
        engine.restore_connectivity()
        assert prescribe(1.0) == "ok"
        assert gbom.entries[-1].enforcement_result == "PERMIT"
    finally:
        enclave.cleanup()


# ----------------------------------------------------- bug 6: TOCTOU binding
def test_policy_tightened_between_decision_and_execution():
    store = CausalPolicyStore(node_id="t6")
    store.update("limit", 10.0)
    enclave = Enclave(memory_name="test_toctou", simulate_latency=False)
    gbom = GBOMLog()
    engine = EHVEngine(epoch_duration=60, policy_store=store, enclave=enclave, gbom_log=gbom)
    executed, calls = [], []
    try:
        def constraint(policies, dose):
            ok = dose <= policies.get("limit", 0)
            if not calls:                         # tighten after the first decision
                store.update("limit", 2.0)
            calls.append(ok)
            return ok

        @engine.enforce(constraint)
        def prescribe(dose):
            executed.append(dose)

        with pytest.raises(GovernanceError):
            prescribe(5.0)
        assert executed == []
        assert calls == [True, False]             # re-decided under the new policy
        assert gbom.entries[-1].enforcement_result == "DENY"
        assert gbom.entries[-1].policy_hash == store.get_hash()
    finally:
        enclave.cleanup()


def test_epoch_changed_between_decision_and_execution_denies():
    store = CausalPolicyStore(node_id="t6b")
    store.update("limit", 10.0)
    enclave = Enclave(memory_name="test_toctou_epoch", simulate_latency=False)
    engine = EHVEngine(epoch_duration=60, policy_store=store, enclave=enclave,
                       gbom_log=GBOMLog())
    executed = []
    try:
        def constraint(policies, dose):
            engine.invalidate_epoch()             # partition after the decision
            return True

        @engine.enforce(constraint)
        def prescribe(dose):
            executed.append(dose)

        with pytest.raises(GovernanceError):
            prescribe(1.0)
        assert executed == []
    finally:
        enclave.cleanup()


# ------------------------------------------------------ bug 7: digest cache
class _CountingHashlib:
    def __init__(self, real):
        self.real, self.n = real, 0

    def sha256(self, *a, **k):
        self.n += 1
        return self.real.sha256(*a, **k)


def test_policy_digest_cached_on_hot_path(monkeypatch):
    counter = _CountingHashlib(store_mod.hashlib)
    monkeypatch.setattr(store_mod, "hashlib", counter)
    store = CausalPolicyStore(node_id="t7")
    store.update("limit", 10.0)
    enclave = Enclave(memory_name="test_digest_cache", simulate_latency=False)
    engine = EHVEngine(epoch_duration=3600, policy_store=store, enclave=enclave,
                       gbom_log=GBOMLog())
    try:
        @engine.enforce(lambda p, dose: dose <= p.get("limit", 0))
        def prescribe(dose):
            return "ok"

        for _ in range(50):
            prescribe(1.0)
        assert counter.n <= 1
        store.update("limit", 5.0)
        h = store.get_hash()
        assert counter.n == 2 and store.get_hash() == h
    finally:
        enclave.cleanup()


def test_digest_includes_vector_clocks():
    a = CausalPolicyStore(node_id="A")
    a.update("limit", 1.0)
    b = CausalPolicyStore(node_id="B")
    b.update("limit", 1.0)
    assert a.get_all() == b.get_all()
    assert a.get_hash() != b.get_hash()


def test_lww_digest_invalidated_on_merge():
    a = PolicyStore(node_id="A")
    a.update("x", 1.0, ts=100)
    h1 = a.get_hash()
    b = PolicyStore(node_id="B")
    b.update("x", 2.0, ts=200)
    a.merge(b)
    assert a.get_hash() != h1 and a.get_hash() == b.get_hash()


# ------------------------------------------- code-review follow-ups (bugs 2-6)
class _NoPartitionEnclave:
    """TEE adapter without partition()/restore_connectivity()."""
    def __init__(self):
        self.h, self.n = "", 0

    def attest(self, h):
        self.n += 1
        self.h = h
        return {"attestation_status": "VALID", "policy_hash": h, "epoch_id": self.n}

    def verify_epoch(self, h):
        return h == self.h

    def invalidate(self):
        self.h = ""


def test_fail_closed_without_enclave_partition_support():
    store = CausalPolicyStore(node_id="r1")
    store.update("limit", 10.0)
    engine = EHVEngine(epoch_duration=60, policy_store=store,
                       enclave=_NoPartitionEnclave(), gbom_log=GBOMLog())

    @engine.enforce(lambda p, d: True)
    def act(d):
        return "ok"

    assert act(1) == "ok"
    engine.invalidate_epoch()
    with pytest.raises(GovernanceError, match="fail-closed"):
        act(1)
    engine.restore_connectivity()
    assert act(1) == "ok"


def test_malformed_attestation_report_denies_and_logs():
    class Bad(_NoPartitionEnclave):
        def attest(self, h):
            return {"policy_hash": h, "status": "VALID"}   # no epoch_id

    store = CausalPolicyStore(node_id="r2")
    store.update("limit", 1.0)
    gbom = GBOMLog()
    engine = EHVEngine(policy_store=store, enclave=Bad(), gbom_log=gbom)

    @engine.enforce(lambda p: True)
    def act():
        return "ok"

    with pytest.raises(GovernanceError):
        act()
    assert gbom.entries[-1].enforcement_result == "DENY"


def test_conflicted_key_read_via_json_escalates():
    import json
    a = CausalPolicyStore(node_id="A")
    b = CausalPolicyStore(node_id="B")
    a.update("mode", "strict")
    b.update("mode", "lenient")
    a.merge(b)
    gbom = GBOMLog()
    engine = EHVEngine(policy_store=a, enclave=_NoPartitionEnclave(), gbom_log=gbom)

    @engine.enforce(lambda p: json.loads(json.dumps(dict(p)))["mode"] == "lenient")
    def act():
        return "ok"

    with pytest.raises(GovernanceError):
        act()
    assert gbom.entries[-1].enforcement_result == "ESCALATE"


def test_dfa_index_never_allows_revoked_edge():
    from ehv.gcd.dfa import DEAD_STATE
    dfa = build_clinical_dosage_dfa(max_dose=2.0)
    s = dfa.transition(dfa.start, "administer")
    assert "2.0" in dfa.allowed_tokens(s)
    dfa.transitions[(s, "2.0")] = DEAD_STATE         # same length, in place
    assert "2.0" not in dfa.allowed_tokens(s)
    assert mask_logits({"2.0": 1.0}, ["administer"], dfa)["2.0"] == -float("inf")


def test_out_of_order_signed_updates_for_different_keys_accepted():
    s = CausalPolicyStore(node_id="edge", issuer_keys=KEYS)
    hq = PolicyIssuer("hq", KEYS["hq"])
    u1 = hq.sign("limit_a", 0.5)
    u2 = hq.sign("limit_b", 1.0)
    s.apply_signed(u2)
    s.apply_signed(u1)                                # older clock, other key
    assert s.get("limit_a") == 0.5 and s.get("limit_b") == 1.0
    with pytest.raises(PolicyUpdateRejected, match="replay"):
        s.apply_signed(u1)


def test_authenticated_merge_does_not_trust_rejected_entries_bounds():
    keys = {"A": b"ka", "B": b"kb"}
    src = CausalPolicyStore(node_id="src")
    # B's entry claims A:9 (never issued) -> must be rejected; A's entry
    # depends on B:5, which is only "known" through that rejected entry.
    from ehv.sync.store import PolicyEntry, sign_update
    b_upd = sign_update("x", 1.0, "B", {"A": 9, "B": 5}, keys["B"])
    a_upd = sign_update("y", 2.0, "A", {"A": 1, "B": 5}, keys["A"])
    src._entries = {"x": [PolicyEntry(1.0, VectorClock(b_upd.vclock), "B", b_upd.signature)],
                    "y": [PolicyEntry(2.0, VectorClock(a_upd.vclock), "A", a_upd.signature)]}
    dst = CausalPolicyStore(node_id="dst", issuer_keys=keys)
    dst.merge(src)
    assert dst.get("x") is None and dst.get("y") is None


def test_causal_update_rejects_timestamp_and_accepts_dict_clock():
    s = CausalPolicyStore(node_id="edge", issuer_keys=KEYS)
    with pytest.raises(PolicyUpdateRejected, match="timestamp"):
        s.update("limit", 1.0, 1700000000.0)
    from ehv.sync.store import sign_update
    u = sign_update("limit", 0.75, "hq", {"hq": 1}, KEYS["hq"])
    s.update("limit", 0.75, {"hq": 1}, issuer="hq", signature=u.signature)
    assert s.get("limit") == 0.75
