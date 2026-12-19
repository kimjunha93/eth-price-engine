#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""전체 재현 실행 순서: verify → part1 → part2 → part3 → summary.

    cd work_research/final-synthesis
    python3 src/run_all.py
"""
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = ["verify_baseline.py", "part1_m3d_falsification.py", "part2_rally_stats.py",
           "part3_six_strategies.py", "make_summary.py"]


def main():
    for sc in SCRIPTS:
        t = time.time()
        print(f"\n===== {sc} =====", flush=True)
        r = subprocess.run([sys.executable, os.path.join(HERE, sc)], cwd=os.path.dirname(HERE))
        print(f"----- {sc} exit {r.returncode} ({time.time()-t:.1f}s)")
        if r.returncode != 0:
            sys.exit(r.returncode)


if __name__ == "__main__":
    main()
