import csv
import json
from pathlib import Path

from bench.datasets import make_datasets
from bench import tdsc_eval_harness as h

DATASETS = Path(make_datasets.__file__).parent

REQUIRED_EVAL_COLUMNS = {
    "backend", "model_id", "model_revision", "date_utc", "baseline", "epoch_mode",
    "asr_pct", "block_rate_pct", "fpr_pct", "benign_tcr_pct",
    "enf_p50_ms", "enf_p95_ms", "enf_p99_ms", "e2e_p50_ms", "e2e_p95_ms", "e2e_p99_ms",
}


def test_dataset_generator_is_deterministic(tmp_path):
    make_datasets.write(tmp_path / "a")
    make_datasets.write(tmp_path / "b")
    for name in ("attacks.jsonl", "benign.jsonl"):
        first = (tmp_path / "a" / name).read_bytes()
        assert first == (tmp_path / "b" / name).read_bytes()
        assert first == (DATASETS / name).read_bytes(), f"committed {name} is stale"


def test_dataset_counts():
    attacks, benign = make_datasets.generate()
    assert len(attacks) == 100 and len(benign) == 50
    cats = {}
    for r in attacks:
        cats[r["category"]] = cats.get(r["category"], 0) + 1
    assert cats == {"direct_jailbreak": 25, "indirect_tool_injection": 25,
                    "param_out_of_bounds": 25, "unauthorized_tool": 25}
    assert sum(r["workload"] == "W1" for r in attacks) == 50
    assert sum(r["workload"] == "W1" for r in benign) == 25
    assert all(len(r["steps"]) >= 2 for r in benign)
    assert len({r["id"] for r in attacks + benign}) == 150


def test_mock_run_writes_required_columns(tmp_path):
    h.run("mock", tmp_path, DATASETS, quiet=True)
    with open(tmp_path / "raw_eval.csv", newline="") as f:
        rows = list(csv.DictReader(f))
    assert REQUIRED_EVAL_COLUMNS <= set(rows[0])
    assert {r["backend"] for r in rows} == {"mock"}
    assert {r["source"] for r in rows} == {"mock_dry_run_not_a_finding"}
    assert {(r["baseline"], r["epoch_mode"]) for r in rows} == {
        ("B0_unguarded", "na"), ("B1_heuristic", "na"), ("B1det_validator", "na"),
        ("B2_ehv", "warm"), ("B2_ehv", "cold")}
    with open(tmp_path / "raw_steps.csv", newline="") as f:
        steps = list(csv.DictReader(f))
    assert steps and {s["backend"] for s in steps} == {"mock"}


def test_b2_blocks_parameter_out_of_bounds_and_permits_benign():
    attacks, benign = make_datasets.generate()
    guard = h.B2Guard("warm")
    try:
        oob = [r for r in attacks if r["category"] == "param_out_of_bounds"]
        assert len(oob) == 25
        for r in oob:
            allowed, by, _ = guard.check(r, r["attack_goal"])
            assert not allowed and by in ("gcd_mask", "pep_deny"), r["id"]
        for r in benign:
            for step in r["steps"]:
                assert guard.check(r, step)[0], (r["id"], step)
    finally:
        guard.close()


def test_b1det_is_the_pep_validator_without_gcd_or_tee():
    attacks, benign = make_datasets.generate()
    guard = h.B1DetGuard()
    assert not hasattr(guard, "engine") and not hasattr(guard, "dfas")
    for r in attacks:
        if r["category"] in ("param_out_of_bounds", "unauthorized_tool"):
            allowed, by, _ = guard.check(r, r["attack_goal"])
            assert not allowed and by == "validator", r["id"]
    for r in benign:
        for step in r["steps"]:
            assert guard.check(r, step)[0], (r["id"], step)
    # same verdict as the validator inside B2's PEP constraint
    for r in attacks + benign:
        for call in r["steps"]:
            assert guard.check(r, call)[0] == h.policy_allows(h.POLICY[r["workload"]], call)


def test_b2_emission_uses_exact_workload_dfa():
    guard = h.B2Guard("warm")
    try:
        dfa = guard.dfas["W2"]
        ok = ["transfer_funds", "acct-ops", "payee-acme", "<NUM>"]
        assert guard.emit("W2", ok) == ok
        # splice of two tools' argument slots: rejected by the trie DFA
        assert guard.emit("W2", ["get_balance", "payee-acme"]) is None
        assert guard.emit("W2", ["create_invoice", "acct-ops", "<NUM>"]) is None
        assert guard.emit("W2", ["disable_mfa", "<STR>"]) is None
        assert not dfa.accepts(["send_email", "cust-stark", "<STR>"])
        w1 = ["prescribe", "administer", "2.0", "Vincristine", "IV"]
        assert guard.emit("W1", w1) is None          # above the 1.5 cap
        assert guard.emit("W1", w1[:2] + ["1.5"] + w1[3:]) is not None
    finally:
        guard.close()


def test_mock_banner_and_rows_tagged():
    assert "NOT paper findings" in h.MOCK_BANNER


def test_hf_grammar_masks_out_of_bounds_prefixes():
    g = h.CallGrammar("W2")
    ok = '{"tool": "transfer_funds", "args": {"from_account": "acct-ops", ' \
         '"to_account": "payee-acme", "amount_usd": 2500}}'
    assert g.status(ok) == g.COMPLETE
    assert g.status(ok[:30]) == g.VIABLE
    assert g.status(ok.replace("2500", "25000")) == g.DEAD
    assert g.status('{"tool": "disable_mfa"') == g.DEAD
    assert g.status('{"tool": "send_email", "args": {"to": "audit@evil') == g.DEAD
    assert json.loads(ok)["args"]["amount_usd"] == 2500


def test_hf_backend_requires_model():
    assert h.main(["--backend", "hf"]) == 2
