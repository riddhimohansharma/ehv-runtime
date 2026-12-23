.PHONY: unit_test demo gcd_demo test bench tdsc_dry_run all clean

unit_test:
	PYTHONPATH=. pytest tests/

demo:
	python3 examples/clinical_dosage.py
	python3 examples/latency_bench.py

gcd_demo:
	python3 examples/gcd_dosage.py

test:
	python3 experiments/crdt_convergence.py
	python3 experiments/epoch_staleness.py
	python3 experiments/gbom_audit.py

bench:
	PYTHONPATH=. python3 bench/sev_snp_benchmark.py
	PYTHONPATH=. python3 bench/measure_enforcement.py

# Offline dry run of the TDSC harness (mock backend: NOT paper findings).
# Plot step is optional ('-'): it needs a working matplotlib.
tdsc_dry_run:
	PYTHONPATH=. python3 bench/datasets/make_datasets.py
	PYTHONPATH=. python3 bench/tdsc_eval_harness.py --backend mock --out bench/output/tdsc_mock
	-PYTHONPATH=. python3 bench/plot_tdsc_figures.py --in bench/output/tdsc_mock/raw_eval.csv

all: unit_test demo gcd_demo test bench

clean:
	find . -type d -name "__pycache__" -exec rm -rf {} +
	find . -type f -name "*.pyc" -delete
