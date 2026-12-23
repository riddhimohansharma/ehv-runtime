"""SEV-SNP benchmark harness.

Two modes, never mixed in one output file:

  --mode simulated (default)
      Gaussian draws (seed 7) around hand-set per-stage means. Writes the
      existing bench/output/{latency,throughput}_results.csv,
      benchmark_summary.{json,md} and *_plot.png. These are SIMULATED
      projections, not measurements. Code path unchanged from v2.

  --mode live-snp
      Runs inside an AMD SEV-SNP guest only. Requires /dev/sev-guest and the
      `snpguest` CLI. Times N calls of
      `snpguest report <tmp>/report.bin <tmp>/request.bin --random`
      (cold path: attestation report) and the in-epoch hot path
      (policy-hash + epoch compare + GCD mask, existing ehv code).
      Writes bench/output/live_snp/live_snp_raw.csv (source=measured) and
      live_snp_metadata.json. Never writes the simulated files.
"""
import os
import sys
import json
import time
import math
import random
import argparse
from pathlib import Path

SEV_GUEST_DEVICE = "/dev/sev-guest"


def run_simulated():
    import pandas as pd
    import matplotlib.pyplot as plt

    random.seed(7)

    # Set output path relative to this script
    out = Path(__file__).parent / 'output'
    out.mkdir(exist_ok=True)

    rows = []
    scenarios = [
        ("W1_safe_permit", 0.38, 0.11, 0.16, 0.02, "PERMIT"),
        ("W2_unsafe_deny", 0.38, 0.12, 0.18, 0.02, "DENY"),
        ("W3_ambiguous_escalate", 0.38, 0.13, 0.20, 0.03, "ESCALATE"),
        ("W4_policy_update", 0.38, 0.15, 0.24, 0.04, "PERMIT"),
        ("W5_partition_fail_closed", 0.38, 0.16, 0.28, 0.05, "DENY"),
    ]

    for name, base, gcd, attn, repl, outcome in scenarios:
        base_ms = max(0.05, random.gauss(base, base*0.05))
        gcd_ms = max(0.01, random.gauss(gcd, gcd*0.08))
        attn_ms = max(0.01, random.gauss(attn, attn*0.08))
        repl_ms = max(0.005, random.gauss(repl, repl*0.10))
        total_ms = base_ms + gcd_ms + attn_ms + repl_ms
        rows.append({
            "scenario": name,
            "baseline_ms": round(base_ms, 4),
            "gcd_ms": round(gcd_ms, 4),
            "attestation_ms": round(attn_ms, 4),
            "policy_update_ms": round(repl_ms, 4),
            "total_ms": round(total_ms, 4),
            "outcome": outcome,
            "throughput_tokens_per_s": round(1000.0 / total_ms, 2)
        })

    df = pd.DataFrame(rows)
    df.to_csv(out / 'latency_results.csv', index=False)

    thr = df[['scenario', 'throughput_tokens_per_s']].copy()
    thr.to_csv(out / 'throughput_results.csv', index=False)

    plt.figure(figsize=(10, 5))
    plt.bar(df['scenario'], df['total_ms'], color=['#4C78A8'])
    plt.ylabel('Total latency (ms)')
    plt.xticks(rotation=25, ha='right')
    plt.tight_layout()
    plt.savefig(out / 'latency_plot.png', dpi=180)
    plt.close()

    plt.figure(figsize=(10, 5))
    plt.bar(df['scenario'], df['throughput_tokens_per_s'], color=['#F58518'])
    plt.ylabel('Throughput (tokens/s)')
    plt.xticks(rotation=25, ha='right')
    plt.tight_layout()
    plt.savefig(out / 'throughput_plot.png', dpi=180)
    plt.close()

    summary = {
        'mean_total_ms': round(float(df['total_ms'].mean()), 4),
        'p95_total_ms': round(float(df['total_ms'].quantile(0.95)), 4),
        'mean_throughput_tokens_per_s': round(float(df['throughput_tokens_per_s'].mean()), 2),
        'best_case_ms': round(float(df['total_ms'].min()), 4),
        'worst_case_ms': round(float(df['total_ms'].max()), 4)
    }
    Path(out / 'benchmark_summary.json').write_text(json.dumps(summary, indent=2))
    Path(out / 'benchmark_summary.md').write_text('\n'.join([f"- {k}: {v}" for k, v in summary.items()]))

    print("--- Latency & Throughput Projections ---")
    print(df.to_string(index=False))
    print("\n--- Summary ---")
    print(json.dumps(summary, indent=2))


# ---------------------------------------------------------------------------
# live-snp mode (measured; stdlib only)
# ---------------------------------------------------------------------------

def _percentile(sorted_vals, q):
    """Nearest-rank percentile on a pre-sorted list."""
    if not sorted_vals:
        return float("nan")
    k = max(0, min(len(sorted_vals) - 1, math.ceil(q * len(sorted_vals)) - 1))
    return sorted_vals[k]


def _cpu_model():
    try:
        with open("/proc/cpuinfo") as f:
            for line in f:
                if line.lower().startswith("model name"):
                    return line.split(":", 1)[1].strip()
    except OSError:
        pass
    import platform
    return platform.processor() or platform.machine() or "unknown"


def _run_text(cmd):
    import subprocess
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except (OSError, subprocess.TimeoutExpired) as e:
        return -1, str(e)


def _hot_path_samples(n):
    """In-epoch hot path with existing ehv code: policy hash + epoch compare
    + GCD mask check. No SNP instruction is involved; this is guest CPU time."""
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from ehv.enclave.enclave import Enclave
    from ehv.gcd.grammar import build_clinical_dosage_dfa
    from ehv.gcd.masker import mask_logits
    from ehv.sync.store import PolicyStore

    # Deliberately left on the legacy LWW PolicyStore (the engine default is
    # now CausalPolicyStore) so this timing path stays comparable with earlier
    # runs; do not change without re-labelling the outputs.
    store = PolicyStore(node_id="live_snp")
    store.update("limit_Vincristine", 1.5)
    enclave = Enclave(memory_name=f"snp{os.getpid()}", simulate_latency=False)
    enclave.attest(store.get_hash())
    dfa = build_clinical_dosage_dfa(max_dose=1.5)
    vocab = sorted(dfa.alphabet)
    logits = {t: 1.0 for t in vocab}
    prefix = ["administer"]
    samples = []
    try:
        for _ in range(n):
            t0 = time.perf_counter()
            ok = enclave.verify_epoch(store.get_hash())
            masked = mask_logits(logits, prefix, dfa)
            ok = ok and masked["2.0"] == -float("inf")
            samples.append((time.perf_counter() - t0) * 1000.0)
            if not ok:
                raise RuntimeError("hot-path check returned unexpected result")
    finally:
        enclave.cleanup()
    return samples


def run_live_snp(iterations, hot_iterations, out_dir, snpguest="snpguest",
                 device=None):
    import csv
    import shutil
    import subprocess
    import tempfile
    from datetime import datetime, timezone

    device = device or SEV_GUEST_DEVICE
    if not os.path.exists(device):
        sys.stderr.write(
            f"ERROR: {device} not found. --mode live-snp must run inside an "
            "AMD SEV-SNP guest VM with the sev-guest driver loaded. "
            "No measurements were taken; use --mode simulated for projections.\n")
        return 2
    exe = shutil.which(snpguest)
    if exe is None:
        sys.stderr.write(
            f"ERROR: '{snpguest}' CLI not found on PATH. Install snpguest "
            "(github.com/virtee/snpguest) inside the guest, or pass --snpguest PATH.\n")
        return 2

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    cpu = _cpu_model()
    started = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    rows = []

    with tempfile.TemporaryDirectory() as tmp:
        report = os.path.join(tmp, "report.bin")
        request = os.path.join(tmp, "request.bin")
        for i in range(iterations):
            t0 = time.perf_counter()
            p = subprocess.run([exe, "report", report, request, "--random"],
                               capture_output=True, text=True)
            dt = (time.perf_counter() - t0) * 1000.0
            if p.returncode != 0:
                sys.stderr.write(
                    f"ERROR: snpguest report failed on iteration {i} "
                    f"(exit {p.returncode}): {p.stderr.strip()}\n")
                return 3
            rows.append(("cold_attestation_report", i, dt))
        _, version = _run_text([exe, "--version"])
        tcb_rc, tcb = _run_text([exe, "display", "report", report])

    for i, dt in enumerate(_hot_path_samples(hot_iterations)):
        rows.append(("hot_in_epoch_check", i, dt))

    csv_path = out_dir / "live_snp_raw.csv"
    with open(csv_path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["source", "mode", "path", "iteration", "latency_ms",
                    "cpu_model", "date_utc"])
        for path, i, dt in rows:
            w.writerow(["measured", "live-snp", path, i, f"{dt:.6f}", cpu, started])

    meta = {
        "source": "measured",
        "mode": "live-snp",
        "date_utc": started,
        "cpu_model": cpu,
        "device": device,
        "snpguest_version": version.strip(),
        "snpguest_display_report_rc": tcb_rc,
        "snpguest_display_report": tcb if tcb_rc == 0 else None,
        "cold_path": "snpguest report <tmp>/report.bin <tmp>/request.bin --random (subprocess wall time)",
        "hot_path": "PolicyStore.get_hash + Enclave.verify_epoch + mask_logits (guest CPU time, no SNP instruction)",
        "iterations_cold": iterations,
        "iterations_hot": hot_iterations,
    }
    (out_dir / "live_snp_metadata.json").write_text(json.dumps(meta, indent=2))

    print("--- live-snp MEASURED results (source=measured) ---")
    print(f"CPU: {cpu}")
    for path in ("cold_attestation_report", "hot_in_epoch_check"):
        vals = sorted(dt for p, _, dt in rows if p == path)
        print(f"{path}: n={len(vals)} p50={_percentile(vals, .50):.4f}ms "
              f"p95={_percentile(vals, .95):.4f}ms p99={_percentile(vals, .99):.4f}ms")
    print(f"Wrote {csv_path}")
    return 0


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--mode", choices=["simulated", "live-snp"], default="simulated",
                    help="simulated (default, projections) or live-snp (measured, SNP guest only)")
    ap.add_argument("--iterations", type=int, default=100,
                    help="live-snp: number of snpguest report calls (cold path)")
    ap.add_argument("--hot-iterations", type=int, default=10000,
                    help="live-snp: number of in-epoch hot-path samples")
    ap.add_argument("--out", default=str(Path(__file__).parent / "output" / "live_snp"),
                    help="live-snp output directory (simulated mode ignores this)")
    ap.add_argument("--snpguest", default="snpguest", help="live-snp: snpguest executable")
    args = ap.parse_args(argv)
    if args.iterations < 1 or args.hot_iterations < 1:
        ap.error("--iterations and --hot-iterations must be >= 1")
    return args


def main(argv=None):
    args = parse_args(argv)
    if args.mode == "simulated":
        run_simulated()
        return 0
    return run_live_snp(args.iterations, args.hot_iterations, args.out, args.snpguest)


if __name__ == '__main__':
    sys.exit(main())
