import os
import subprocess
import sys
from pathlib import Path

import pytest

from bench import sev_snp_benchmark as snp

ROOT = Path(__file__).resolve().parent.parent


def test_mode_defaults_to_simulated():
    args = snp.parse_args([])
    assert args.mode == "simulated"
    assert args.iterations == 100


def test_mode_accepts_live_snp_and_rejects_unknown():
    assert snp.parse_args(["--mode", "live-snp", "--iterations", "5"]).iterations == 5
    with pytest.raises(SystemExit):
        snp.parse_args(["--mode", "hardware"])
    with pytest.raises(SystemExit):
        snp.parse_args(["--mode", "live-snp", "--iterations", "0"])


def test_live_snp_fails_cleanly_without_device(tmp_path, capsys):
    rc = snp.run_live_snp(3, 3, tmp_path / "out", device=str(tmp_path / "no-sev-guest"))
    assert rc != 0
    assert "not found" in capsys.readouterr().err
    assert not (tmp_path / "out").exists()


@pytest.mark.skipif(os.path.exists(snp.SEV_GUEST_DEVICE), reason="running inside an SNP guest")
def test_live_snp_cli_exits_nonzero_off_hardware(tmp_path):
    p = subprocess.run([sys.executable, str(ROOT / "bench" / "sev_snp_benchmark.py"),
                        "--mode", "live-snp", "--out", str(tmp_path / "out")],
                       capture_output=True, text=True)
    assert p.returncode != 0
    assert "/dev/sev-guest not found" in p.stderr
