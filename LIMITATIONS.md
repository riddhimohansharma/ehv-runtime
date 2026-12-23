# EHV-Runtime: Scope & Limitations

> This document explicitly scopes what the EHV-Runtime **does** and **does not** implement relative to the full EHV architecture described in the paper (arXiv preprint, under review).

## What This Repository Is

EHV-Runtime is a **proof-of-concept** demonstrating the EHV enforcement pattern: decorator-based policy enforcement with CRDT-inspired policy synchronization. It validates the **control flow** of the Hardware-Rooted Zero-Trust Runtime Enforcement architecture.

## Implementation Status

| Paper Pillar | Claim | Runtime Status | Notes |
|:---|:---|:---|:---|
| **Pillar 1: CRDT Policy Sync** | distributed causal policy synchronization | ✅ **Implemented** (single process) | `CausalPolicyStore` uses vector clocks for causal ordering, removing the physical-clock dependency behind Threat T7. Multi-node behaviour is exercised only through the in-process `NetworkSimulator` (simulated). `CausalPolicyStore` is the engine's default store; the LWW `PolicyStore` is legacy and insecure. Concurrent updates resolve to the stricter policy (numeric `min` by default, set intersection; otherwise a deterministic tie-break that flags the key as conflicted, and the PEP ESCALATEs decisions that read it). Update authentication uses per-issuer HMAC-SHA256 as a stand-in for Ed25519 signatures (symmetric keys: a verifier could forge, no non-repudiation); it is opt-in (`issuer_keys`), and without it local writes and replica merges are unauthenticated. |
| **Pillar 2: TEE Attestation Caching** | Hardware-rooted TEE with epoch-based attestation | ⚠️ **Simulated** | `Enclave.attest()` always returns `VALID` with a hard-coded measurement string. Fail-closed partition semantics are implemented in the engine: after `invalidate_epoch()`, attestation cannot be renewed and all actions are denied, also after the epoch expires, until `restore_connectivity()`; the next action then re-attests (covered by unit tests). |
| **Pillar 3: PEP in JIT** | Token-generation layer enforcement inside TEE | ✅ **Implemented** (outside any TEE) | `LogitsMasker` DFA engine implements token-level logits masking (Appendix A) over a synthetic vocabulary; no LLM tokenizer adapter. `build_dfa_from_rules` builds a prefix-tree DFA whose language is exactly the union of its rules (an earlier version shared states by position and over-generated). The PEP binds each decision to the policy digest and epoch id and re-checks both just before the tool runs; that re-check and the tool call are not one atomic step. |
| **Identity Model** | SPIFFE workload identity + SVID | ⚠️ **Stub** | `WorkloadIdentity` / `SVIDManager` are in-memory data structures (no X.509/JWT SVIDs, no SPIRE agent) and are not wired into the engine. |
| **GBOM** | Cryptographic audit receipt per decision | ✅ **Implemented** | `GBOMLog` is a linear SHA-256 hash chain (not a Merkle tree) recording each decision with the (simulated) TEE measurement; exports OSCAL v1.1.2-shaped JSON that is not validated against the NIST schema. |
| **Formal Verification** | Non-compliance unreachable in the model | ⚠️ **Bounded Only** | TLA+ v3 model (`EHV.tla`, `EHV.cfg`: `MaxPolicyVersion = 3`, `MaxDose = 3`) with policy-dependent safety, decide/execute binding, rollback attempts, and four mutant configs (`EHV_mut_*.cfg`) that each disable one check. TLC re-run pending (the earlier v2 run: 324 distinct states, no violation, but its invariant did not depend on policy). The result holds for that bounded model under its trust assumptions (correct TEE, attestation, PEP); there is no refinement mapping to the Python code. Unbounded verification via inductive invariants (TLAPS) is future work. |

## Threat Model & Mitigations

| Threat ID | Description | v2 Status / Mitigation |
|:---|:---|:---|
| **T2 - StackWarp Zen 1-5** | CPU stack state leaked via interrupt timing. | Requires AMD guest firmware update schedule (operational control). |
| **T7 - Clock-Skew / NTP Poisoning** | Attacker poisons LWW CRDT state via physical clocks. | **Mitigated**: `CausalPolicyStore` (engine default) uses vector clocks to establish partial causal ordering, removing physical clock dependencies. |
| **Policy rollback / forged vector clock** | Attacker injects a looser policy with an inflated or replayed clock. | **Mitigated in the prototype**: unsigned updates with a caller-chosen clock are rejected; with `issuer_keys`, updates need an allow-listed issuer and a valid HMAC-SHA256 tag (stand-in for Ed25519), may advance only the issuer's own clock component, and must strictly dominate that issuer's last accepted clock. Concurrent looser updates lose to the stricter policy. |

## Benchmark Interpretation

Three kinds of numbers appear in this repository and are never mixed in one file:

- **Simulated:** `bench/sev_snp_benchmark.py --mode simulated` (default) draws per-stage latencies from Gaussians (seed 7) around hand-set means; the repository does not cite a source for those means. Outputs: `bench/output/latency_results.csv`, `throughput_results.csv`, `benchmark_summary.*`, `*_plot.png`.
- **Measured (local CPU):** `bench/measure_enforcement.py` measured the Python PEP at ~0.015 ms mean (p99 ≤ 0.033 ms) over 10,000 iterations on macOS aarch64, with the simulated TEE's latency disabled and no network (`bench/output/actual_enforcement_latency.csv`).
- **Measured (SEV-SNP):** `bench/sev_snp_benchmark.py --mode live-snp` times `snpguest report` (cold path) and the in-epoch check (hot path) inside an SNP guest, writing `source=measured` rows to `bench/output/live_snp/`. **It has not been run yet; there are no hardware results in this repository.**

The TDSC harness (`bench/tdsc_eval_harness.py`) `mock` backend replays scripted plans; its B1det baseline runs B2's deterministic argument/schema validator without GCD or the TEE/epoch layer, so B2 minus B1det isolates what GCD and TEE/epoch binding add; its outputs are pipeline dry runs whose rates follow from dataset construction and are not findings. Its B2 "cold epoch" ablation re-runs the simulated attestation path only, so it does not include hardware attestation latency.

## Future Work

- [ ] Multi-node network partition testing on distributed nodes.
- [ ] Integration with physical Intel TDX / AMD SEV-SNP enclaves (run `--mode live-snp` on an SNP guest).
- [ ] Direct binding to a real LLM tokenizer adapter (vLLM / Hugging Face); the TDSC harness `hf` backend is a first, not-yet-run step.
- [ ] Refinement mapping between `EHV.tla` and the Python engine.
- [ ] TLAPS proof generation for unbounded state space verification.

---
*See also the Artifact Fidelity table in [README.md](README.md#-artifact-fidelity).*
