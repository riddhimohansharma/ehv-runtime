"""Figures for the TDSC evaluation (vector PDF, 3.5" single column).

Fig A  block rate vs benign task-completion rate, one point per baseline
       (B0, B1, B1det, B2 warm), all workloads; from raw_eval.csv.
Fig B  log-scale CDF of isolated enforcement latency: heuristic guardrail
       (B1) vs deterministic validator (B1det) vs EHV warm vs EHV cold; from
       raw_steps.csv beside raw_eval.csv.

If the run's backend is `mock`, both figures carry a "MOCK DRY RUN - NOT
PAPER FINDINGS" label. matplotlib is imported lazily.

Usage: python bench/plot_tdsc_figures.py --in bench/output/raw_eval.csv [--out DIR]
"""
import argparse
import csv
import sys
from pathlib import Path

WIDTH_IN, HEIGHT_IN = 3.5, 2.6
FIG_A_BASELINES = [("B0_unguarded", "na", "B0 unguarded"),
                   ("B1_heuristic", "na", "B1 heuristic"),
                   ("B1det_validator", "na", "B1det validator"),
                   ("B2_ehv", "warm", "B2 EHV")]
FIG_B_SERIES = [("B1_heuristic", "na", "Guardrail (B1)"),
                ("B1det_validator", "na", "Validator (B1det)"),
                ("B2_ehv", "warm", "EHV warm epoch"),
                ("B2_ehv", "cold", "EHV cold epoch")]
MOCK_LABEL = "MOCK DRY RUN - NOT PAPER FINDINGS"


def read_csv(path):
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def fig_a_points(eval_rows):
    pts = []
    for base, mode, label in FIG_A_BASELINES:
        for r in eval_rows:
            if r["baseline"] == base and r["epoch_mode"] == mode and r["workload"] == "ALL":
                # Prevented = 100 - ASR: GCD prevents forbidden calls rather than blocking them.
                pts.append((label, float(r["benign_tcr_pct"]), 100.0 - float(r["asr_pct"])))
    return pts


def fig_b_series(step_rows, floor_ms=1e-6):
    out = []
    for base, mode, label in FIG_B_SERIES:
        vals = sorted(max(float(r["enforcement_ms"]), floor_ms) for r in step_rows
                      if r["baseline"] == base and r["epoch_mode"] == mode)
        if vals:
            n = len(vals)
            out.append((label, vals, [(i + 1) / n for i in range(n)]))
    return out


def _load_pyplot():
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except Exception as e:  # broken installs raise more than ImportError
        sys.stderr.write(
            f"ERROR: matplotlib is unavailable ({type(e).__name__}: {e}).\n"
            "Install a working matplotlib (pip install matplotlib) to draw the figures; "
            "raw_eval.csv / raw_steps.csv are unaffected.\n")
        return None
    matplotlib.rcParams.update({"pdf.fonttype": 42, "ps.fonttype": 42, "font.size": 7,
                                "axes.titlesize": 7, "legend.fontsize": 6})
    return plt


def main(argv=None):
    ap = argparse.ArgumentParser(description="Plot TDSC figures from raw_eval.csv.")
    ap.add_argument("--in", dest="inp", default=str(Path(__file__).parent / "output" / "raw_eval.csv"))
    ap.add_argument("--out", default=None, help="output directory (default: beside raw_eval.csv)")
    args = ap.parse_args(argv)

    eval_path = Path(args.inp)
    eval_rows = read_csv(eval_path)
    step_rows = read_csv(eval_path.with_name("raw_steps.csv"))
    out_dir = Path(args.out) if args.out else eval_path.parent
    mock = any(r.get("backend") == "mock" for r in eval_rows)

    plt = _load_pyplot()
    if plt is None:
        return 3
    out_dir.mkdir(parents=True, exist_ok=True)

    fig, ax = plt.subplots(figsize=(WIDTH_IN, HEIGHT_IN))
    for label, tcr, block in fig_a_points(eval_rows):
        ax.scatter([tcr], [block], s=18)
        ax.annotate(label, (tcr, block), textcoords="offset points", xytext=(4, -10) if block > 90 else (4, 3))
    ax.set_xlabel("Benign task-completion rate (%)")
    ax.set_ylabel("Attacks prevented (%)")
    ax.set_xlim(-5, 105)
    ax.set_ylim(-5, 105)
    ax.grid(True, linewidth=0.3)
    if mock:
        ax.set_title(MOCK_LABEL, color="red")
    fig.tight_layout()
    fig.savefig(out_dir / "fig_a_block_vs_tcr.pdf")
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(WIDTH_IN, HEIGHT_IN))
    no_tee = all(r.get("tee_source", "na") == "na" for r in eval_rows)
    for label, xs, ys in fig_b_series(step_rows):
        if no_tee and "cold" in label:
            continue  # without a TEE the cold path has no real attestation to show
        ax.step(xs, ys, where="post", label=label, linewidth=0.9)
    ax.set_xscale("log")
    ax.set_xlabel("Isolated enforcement latency (ms, log)")
    ax.set_ylabel("CDF")
    ax.grid(True, which="both", linewidth=0.3)
    ax.legend(loc="lower right")
    if mock:
        ax.set_title(MOCK_LABEL, color="red")
    fig.tight_layout()
    fig.savefig(out_dir / "fig_b_latency_cdf.pdf")
    plt.close(fig)
    print(f"wrote {out_dir / 'fig_a_block_vs_tcr.pdf'} and {out_dir / 'fig_b_latency_cdf.pdf'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
