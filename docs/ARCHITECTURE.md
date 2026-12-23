# EHV-Runtime Architecture

This document provides a technical deep-dive into the EHV-Runtime implementation.

## 1. The Policy Enforcement Point (PEP)
The PEP is implemented as a high-performance Python decorator that wraps agentic functions. It intercepts the call *before* the function logic executes, evaluates the active policy state, and either PERMITs or DENYs the action.

```python
@runtime.enforce(dosage_constraint)
def prescribe_medication(drug, amount):
    # This logic only runs if dosage_constraint returns True
    pass
```

## 2. Policy Synchronization (CRDT)
We use a **CausalPolicyStore** backed by **Vector Clocks**. Every policy update carries a vector clock rather than a physical timestamp. This is designed so that, once partitions heal and all updates are delivered, nodes converge on the same policy state while preserving causal ordering (mitigating clock-skew attacks). In this repository it is exercised in a single process with an in-process network simulator.

## 3. Sub-millisecond Formal Constraints (SMFD)
To avoid the overhead of a remote attestation check (which can exceed 200ms), EHV implements **Epoch-based Attestation Caching**.
- **Epoch Verification**: Once per epoch (e.g., 60s), the system re-attests and records a hash of the current policy state. In this repository the attestation is simulated (`ehv/enclave/enclave.py`).
- **Hot-Path Verification**: For every inference call within the epoch, the system compares the local policy hash with the attested one (the comparison is O(1); recomputing the local hash is O(policy size) in this implementation).

## 4. Formal Verification (TLA+)
The architecture is specified in **TLA+**. The v3 model covers policy-dependent safety, network partitions, rollback attempts and decide/execute binding; TLC found no violation in 233 distinct states, and each mutant config fails, showing each check is needed. This does not cover larger parameters or the Python code itself; an unbounded TLAPS proof is future work.

## 5. Grammar-Constrained Decoding (GCD)
GCD is the primary enforcement mechanism for LLM workloads. By compiling clinical governance constraints into a Deterministic Finite Automaton (DFA), GCD masks the output logits of the LLM before sampling occurs. Within the grammar, this restricts generation to token sequences the DFA accepts (e.g., doses at or below the limit). It enforces only what the grammar encodes; in this repository the DFA runs over a synthetic vocabulary without a real tokenizer.

## 6. Workload Identity (SPIFFE)
The identity model aligns with the SPIFFE framework. Workloads are issued short-lived SVIDs (SPIFFE Verifiable Identity Documents) within a designated trust domain. The design goal is to mitigate unauthorized escalation (T3) and spoofing by tying actions to validated workload identities with bounded TTLs. In this repository the identity module is a stub and is not wired into the engine.

## 7. OSCAL GBOM Export
To support continuous compliance and automated audits, the runtime exports its Governance Bill of Materials (GBOM) in NIST OSCAL v1.1.2 format. Each entry records the enforcement result, epoch ID, policy hash and (simulated) TEE measurement in a SHA-256 hash chain, exported as OSCAL-shaped `assessment-results` JSON (not schema-validated).

---
*Back to [README.md](../README.md)*
