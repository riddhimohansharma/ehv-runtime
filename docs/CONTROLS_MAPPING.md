# EHV controls-to-requirements mapping

EHV supports evidence generation for these frameworks. It does not by itself establish compliance, and it does not replace organizational controls, legal review or conformity assessment. Status of each EHV control in this prototype: see the Artifact fidelity table in `README.md`.

| Requirement | EHV control | Evidence artifact | Prototype status |
| --- | --- | --- | --- |
| NIST AI RMF 1.0, GOVERN function (accountability, policies) | Signed policy lifecycle; PAP/PEP/AVP separation | GBOM; policy mutation log | Hash-chained log; signatures not implemented |
| NIST AI RMF 1.0, MANAGE function (post-deployment monitoring, response) | Per-action enforcement; epoch-scoped attestation; fail-closed | GBOM decision records | Enforcement implemented; TEE attestation simulated |
| NIST SP 800-207 (PEP / PDP / PA) | JIT PEP per action; workload identity | Attestation log; decision records | PEP implemented; SPIFFE/SPIRE stubbed |
| NIST SP 800-53 Rev. 5 AC-5 (separation of duties) | Policy authoring (PAP) outside the TEE; enforcement inside; audit outside | Signing-key isolation; GBOM | Design; prototype runs in one process |
| EU AI Act (Reg. 2024/1689) Article 12 (record-keeping) | Per-action records bound to policy digest and epoch | GBOM / OSCAL assessment-results export | Export not validated against the OSCAL schema |
| FDA PCCP guidance for AI-enabled device software functions (Dec 2024) | Policy updates without redeployment via signed versions and epochs | Policy epoch transition log | Implemented in-process |
| Human oversight | `ESCALATE` decision path | Decision record | Implemented |

Subcategory-level mappings (e.g., specific AI RMF subcategory IDs) are intentionally omitted until checked against the source documents.
