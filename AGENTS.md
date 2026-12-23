# ehv-runtime invariants
Rules: `../../os-system/universal.md` (pointer only). Session state, plans, tasks, and decisions live in `os-knowledge/`, not here.
- **Public repo boundary:** Keep only runtime code (`ehv/`), formal model (`EHV.tla`, `EHV.cfg`), benchmarks (`bench/`), examples, and tests here. **Never add manuscript `.tex`, `.bib`, cover letters, submission PDFs, receipts, or private notes** — those live in `os-knowledge/support/P_ehv-tdsc/`.
- **Verification gate:** Run `pytest` (`make test`) before committing. Do not modify existing simulated-mode benchmark outputs when adding live hardware flags.
- **Evidence integrity:** Never mix measured `snpguest`/CPU timings with analytical projections or simulated TEE estimates.
