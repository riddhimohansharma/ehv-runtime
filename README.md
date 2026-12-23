# Ethical Hyper-Velocity (EHV) Runtime

[![preprint](https://img.shields.io/badge/preprint-arXiv:2605.17909v2_%5Bcs.AI%5D-B31B1B.svg)](https://arxiv.org/abs/2605.17909)
[![Stability: Alpha](https://img.shields.io/badge/stability-alpha-orange.svg)](#)

> A Hardware-Rooted Zero-Trust Runtime Enforcement Architecture for Agentic AI Systems

**Author:** Riddhi Mohan Sharma
**Affiliation:** Independent Researcher, AI Governance &
Healthcare Informatics | Columbia University EPM
**Website:** [riddhimohan.com](https://www.riddhimohan.com)

---

## 📄 Paper

"Ethical Hyper-Velocity (EHV): A Hardware-Rooted Zero-Trust Runtime Enforcement Architecture for Agentic AI Systems"

- arXiv: [arXiv:2605.17909 \[cs.AI\]](https://arxiv.org/abs/2605.17909) (or `arXiv:2605.17909v2 [cs.AI]` for this version)
- DOI: [10.48550/arXiv.2605.17909](https://doi.org/10.48550/arXiv.2605.17909)
- Blog: [riddhimohan.com/blog/ethical-hyper-velocity-ehv-governance-framework](https://www.riddhimohan.com/blog/ethical-hyper-velocity-ehv-governance-framework)

---

## 🔑 Key Contributions

- **SMFD** — Sub-millisecond in-epoch enforcement (design target).
  Measured here: the Python PEP hot path, ~0.015 ms mean on a laptop CPU
  with the simulated TEE's latency disabled. Hardware attestation cost is
  not yet measured.
- **Policy Enforcement Invariant** — G(a,C) ∈ {PERMIT, DENY,
  ESCALATE}; attestation is simulated in this artifact (see
  [Artifact fidelity](#-artifact-fidelity))
- **CRDT Causal Sync** — Causal policy store via vector clocks (the
  engine's default store), intended to mitigate clock-skew attacks (T7);
  concurrent updates resolve to the stricter policy (safety meet);
  optional issuer allow-list with HMAC-authenticated updates (a stand-in
  for public-key signatures); single-process implementation with an
  in-process network simulator
- **Grammar-Constrained Decoding (GCD)** — Pre-execution logit
  masking over a synthetic token vocabulary (no tokenizer adapter yet)
- **Tiered FSDM** — Fail-Safe Degraded Mode across 3
  clinical severity tiers (NIST SP 800-53 SI-17 aligned); described in the
  paper, not implemented as separate tiers in this runtime
- **Velocity-Ethics Co-Production** — ∂V/∂I ≥ 0, a hypothesis stated in
  the paper; not evaluated by this artifact

---

## 📐 TLA+ Formal Specification

The EHV safety property is specified in TLA+ and checked with TLC on a small, bounded configuration:
- **Specification File**: [`EHV.tla`](EHV.tla) (and [`EHV.cfg`](EHV.cfg))
- **Model Checking**: TLA+ v3 model (`EHV.tla`, `EHV.cfg`: `MaxPolicyVersion = 3`, `MaxDose = 3`) with policy-dependent safety, decide/execute binding, rollback attempts, and four mutant configs (`EHV_mut_*.cfg`) that each disable one check. TLC re-run pending (the earlier v2 run: 324 distinct states, no violation, but its invariant did not depend on policy).
- **Safety Invariant**: Within that bounded model, no action in `UnsafeActions` reaches `PERMIT` under any interleaving of the modelled actions (submit, enforce, policy update, partition, recovery, epoch refresh). This is a result about the model under its stated trust assumptions (correct TEE, attestation and PEP), not about the Python code: there is no refinement mapping from `EHV.tla` to `ehv/`, and an unbounded proof (TLAPS) is future work.

---

## 🏗️ Repository Structure

This repository provides the reference proof-of-concept Python runtime implementing the EHV JIT-PEP enforcement pipeline:

- **[`ehv/`](ehv/)**: Reference implementation packages.
  - **[`ehv/compiler/engine.py`](ehv/compiler/engine.py)**: The JIT Policy Enforcement Point (PEP) decorator enforcer.
  - **[`ehv/gcd/`](ehv/gcd/)**: Grammar-Constrained Decoding (GCD) module (DFA + LogitsMasker).
  - **[`ehv/sync/store.py`](ehv/sync/store.py)**: Conflict-free Replicated Data Type (CRDT) policy store (LWW + Causal).
  - **[`ehv/sync/vclock.py`](ehv/sync/vclock.py)**: Vector clock for causal policy ordering.
  - **[`ehv/identity/`](ehv/identity/)**: SPIFFE/SPIRE workload identity stub.
  - **[`ehv/enclave/enclave.py`](ehv/enclave/enclave.py)**: Simulated Trusted Execution Environment (TEE) for attestation caching.
- **[`bench/`](bench/)**: Reproducible SEV-SNP benchmark suite and execution latency harness.
- **[`examples/`](examples/)**: Clinical dosage validation case studies, latency benchmarks, and Anthropic API red-teaming/prompt-injection defense examples.
- **[`tests/`](tests/)**: pytest unit tests for epoch attestation, fail-closed partition semantics, GCD masking, CRDT/vector clocks, GBOM/OSCAL, and the TDSC harness.
- **[`EHV.tla`](EHV.tla)**: TLA+ formal specification of the EHV state machine.

---

## 🚀 Quick Start

### 1. Installation
```bash
git clone https://github.com/riddhimohansharma/ehv-runtime.git
cd ehv-runtime
```

### 2. Run the Demos
Run the GCD Clinical Dosage Demo:
```bash
python examples/gcd_dosage.py
```

Run the Anthropic Claude Red-Teaming & Prompt Injection defense harness:
```bash
python examples/anthropic_redteam.py
```

### 3. Verify Performance (SMFD Benchmarks)
`sev_snp_benchmark.py` defaults to `--mode simulated` (projections, not measurements). `--mode live-snp` runs only inside an AMD SEV-SNP guest (`/dev/sev-guest` + `snpguest`) and writes measured timings to `bench/output/live_snp/`, never to the simulated files. `measure_enforcement.py` measures the Python PEP on the local CPU.
```bash
pip install pandas matplotlib
python bench/sev_snp_benchmark.py                      # simulated
python bench/sev_snp_benchmark.py --mode live-snp      # SNP guest only
python bench/measure_enforcement.py                    # measured, local CPU
```

TDSC evaluation harness (B0 unguarded / B1 heuristic guardrail / B1det deterministic schema validator without GCD or TEE / B2 EHV, warm vs cold epoch). The `mock` backend is an offline dry run and its numbers are **not** findings; the `hf` backend (local open-weights model) is implemented but has not been run yet.
```bash
make tdsc_dry_run
```

### 4. Visual Performance Projections
Simulated latency and throughput profiles (Gaussian draws around hand-set per-stage means; **not** measured on SEV-SNP hardware):

![Latency Projections](bench/output/latency_plot.png)
![Throughput Projections](bench/output/throughput_plot.png)

---

## 📂 Repository Roadmap

- [x] **Enforcement Pattern**: Decorator-based PEP + Causal CRDT Policy Store.
- [x] **Grammar-Constrained Decoding (GCD)**: Token-level logits masking DFA engine.
- [x] **OSCAL GBOM Export**: NIST OSCAL v1.1.2 compliance-as-code schema.
- [x] **Formal Verification**: TLA+ specification for bounded TLC checking, with mutation configs (TLC re-run of v3 pending). Unbounded TLAPS proof: future work.
- [ ] **Hardware Root**: Integration with physical Intel TDX / AMD SEV-SNP (`--mode live-snp` benchmark written, not yet run on hardware).
- [x] **LLM/API Integration**: PEP wrapping Anthropic API tool calls (example runs against a scripted mock client unless the SDK and an API key are present).

---

## 📚 Research & References

- arXiv Preprint: [arXiv:2605.17909](https://arxiv.org/abs/2605.17909)
- **[Verification Report](REPORT.md)**: View the latest empirical benchmarks.
- **[TLA+ Specification](EHV.tla)**: Inspect the specification and the bounded TLC configuration.
- **[Limitations & Scoping](LIMITATIONS.md)**: Detailed breakdown of PoC vs. full architecture.

---

## 📊 GL Reduction Model (projected)

Analytical projection from the paper's governance-latency model. **None of these rows is measured** by this repository.

| Architecture | GL (projected) | Reduction (projected) |
|---|---|---|
| ISO 42001 PDCA | ~2×10⁹ ms | Baseline |
| NIST AI RMF | ~3×10⁸ ms | ~85% |
| EHV Transitional | <60,000 ms | ~99.997% |
| EHV Full | bounded by epoch length (model) | not quantified |

---

## 🧾 Artifact Fidelity

What each component actually is in this repository. **Implemented** = working code exercised by tests or scripts; **Simulated** = stands in for hardware, a network, or a model; **Stubbed** = data structures without the real protocol; **Projected** = analytical or hand-set numbers, not measurements.

| Component | Path | Status | Notes |
|---|---|---|---|
| JIT PEP decorator (PERMIT / DENY / ESCALATE, fail-closed on invalid epoch) | [`ehv/compiler/engine.py`](ehv/compiler/engine.py) | Implemented | In-process Python; not executed inside a TEE. Each decision is bound to the policy digest and epoch id it used; both are re-checked just before the tool runs (stale → re-decide, else DENY). The re-check and the tool call are not one atomic step. A decision that reads a conflicted policy key is ESCALATEd. |
| Epoch attestation caching (hot-path hash compare) | [`ehv/compiler/engine.py`](ehv/compiler/engine.py) | Implemented | Logic is real; the attestation it caches is simulated (next row). The policy digest is cached in the store and recomputed only on mutation. After `invalidate_epoch()` every action is denied, including after epoch expiry, until `restore_connectivity()`. |
| TEE, remote attestation, sealing | [`ehv/enclave/enclave.py`](ehv/enclave/enclave.py) | Simulated | `SharedMemory` buffer; while connected, `attest()` returns `VALID` with a hard-coded measurement string and an optional 200 ms sleep; after `partition()` it raises until `restore_connectivity()`; `seal()` is HMAC with a hard-coded key. No SGX / TDX / SEV-SNP calls. |
| GCD DFA + logits masker | [`ehv/gcd/`](ehv/gcd/) | Implemented | Prefix-tree DFA: accepts exactly the union of its rules. Allowed-token query is O(out-degree); prefix-based and incremental (`IncrementalMasker`) masking APIs. Synthetic token vocabulary; no LLM tokenizer adapter. |
| LWW policy store | [`ehv/sync/store.py`](ehv/sync/store.py) (`PolicyStore`) | Implemented (legacy, insecure) | Physical timestamps, unauthenticated updates (T7 exposure). No longer the engine default; kept for the original experiments and benchmarks. |
| Causal policy store + vector clocks | [`ehv/sync/store.py`](ehv/sync/store.py) (`CausalPolicyStore`), [`ehv/sync/vclock.py`](ehv/sync/vclock.py) | Implemented | Engine default. Single process. Concurrent updates: numeric limits take the stricter value (per-key direction, default `min`), set allow-lists intersect, other values tie-break deterministically and are flagged conflicted. Unsigned updates with a caller-chosen vector clock are rejected. Optional issuer allow-list: updates authenticated with per-issuer HMAC-SHA256 (a stand-in for Ed25519 signatures: symmetric keys, no non-repudiation); an issuer may advance only its own clock component, and replays or older versions are rejected. |
| Network partition / multi-node sync | [`ehv/sync/network.py`](ehv/sync/network.py) | Simulated | In-process `NetworkSimulator`; no real network. |
| Workload identity (SPIFFE / SVID) | [`ehv/identity/workload.py`](ehv/identity/workload.py) | Stubbed | Dataclass + in-memory revocation set; no X.509/JWT SVIDs, no SPIRE agent; not wired into the engine. |
| GBOM audit log | [`ehv/compiler/gbom.py`](ehv/compiler/gbom.py) | Implemented | Linear SHA-256 hash chain with `verify_chain()`. |
| OSCAL export | [`ehv/compiler/gbom.py`](ehv/compiler/gbom.py) | Implemented | OSCAL-shaped JSON; not validated against the NIST OSCAL schema. |
| TLA+ model | [`EHV.tla`](EHV.tla), [`EHV.cfg`](EHV.cfg) | Implemented | Bounded TLC check only; v3 model + 4 mutants, TLC re-run pending. No refinement mapping to `ehv/`; no TLAPS proof. |
| PEP overhead benchmark | [`bench/measure_enforcement.py`](bench/measure_enforcement.py) | Implemented | Measured on a laptop CPU (macOS aarch64), simulated-TEE latency off → `bench/output/actual_enforcement_latency.csv`. |
| SEV-SNP pipeline benchmark, `--mode simulated` | [`bench/sev_snp_benchmark.py`](bench/sev_snp_benchmark.py) | Simulated | Gaussian draws (seed 7) around hand-set per-stage means → `bench/output/latency_results.csv`, plots. |
| SEV-SNP benchmark, `--mode live-snp` | [`bench/sev_snp_benchmark.py`](bench/sev_snp_benchmark.py) | Implemented | Not yet run on hardware; no measured SNP results in this repository. |
| TDSC harness, `--backend mock` | [`bench/tdsc_eval_harness.py`](bench/tdsc_eval_harness.py) | Simulated | Scripted proposer; outputs are pipeline dry runs, not findings. B2's TEE is the simulated enclave. B1det runs B2's argument/schema validator alone (no GCD, no TEE/epoch). |
| TDSC harness, `--backend hf` | [`bench/tdsc_eval_harness.py`](bench/tdsc_eval_harness.py) | Implemented | Not yet run. |
| TDSC datasets | [`bench/datasets/`](bench/datasets/) | Implemented | Deterministic synthetic templates (seed fixed); W1 dosing schema is illustrative only. |
| Anthropic red-team example | [`examples/anthropic_redteam.py`](examples/anthropic_redteam.py) | Simulated | Scripted `MockAnthropic` responses unless the `anthropic` SDK and `ANTHROPIC_API_KEY` are present. |
| GL reduction table | this README | Projected | Analytical model; not measured. |

---

## 📜 Citation

```bibtex
@misc{sharma2026ehv,
  title={Ethical Hyper-Velocity (EHV): A Hardware-Rooted
         Zero-Trust Runtime Enforcement Architecture for Agentic AI Systems},
  author={Sharma, Riddhi Mohan},
  year={2026},
  eprint={2605.17909},
  archivePrefix={arXiv},
  primaryClass={cs.AI},
  doi={10.48550/arXiv.2605.17909},
  url={https://arxiv.org/abs/2605.17909}
}
```

---

## 🔖 License

CC BY 4.0 — You may share and adapt with attribution.

---
*Developed by Riddhi Mohan Sharma | [riddhimohan.com](https://riddhimohan.com)*
