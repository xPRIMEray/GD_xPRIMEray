"""HUD-CANON S0: interleaved identity campaign runner (baseline vs candidate).

Runs a Godot history driver N times per history in each of two worktrees, sequentially, in a
reproducible interleaved order derived from a seed (sha256 of seed:round:history decides whether
the baseline or the candidate runs first in each pair). The plan is written before any run, and
every run's command, exit code, wall time, stdout/stderr log and JSON output are recorded.

Preconditions checked before the first run (any failure aborts with nothing executed):
  * the driver file is byte-identical in both trees;
  * no other copy of this campaign is writing to the output directory.

Usage:
  python campaign.py --godot <exe> --baseline <root> --candidate <root> --mode U|L \
      --runs 10 --histories H1,H2,H3,H4,H5,H6 --seed hud-s0 --out <dir>
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time

DRIVERS = {"U": "tools/hud_registry/godot/hud_identity_history.gd", "L": "tools/hud_registry/godot/hud_allocation_ledger.gd"}


def sha256_file(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def plan(runs, histories, seed):
    order = []
    for r in range(1, runs + 1):
        for h in histories:
            first = "B" if int(hashlib.sha256(f"{seed}:{r}:{h}".encode()).hexdigest(), 16) % 2 == 0 else "C"
            second = "C" if first == "B" else "B"
            order += [{"round": r, "history": h, "group": first}, {"round": r, "history": h, "group": second}]
    for i, o in enumerate(order):
        o["seq"] = i + 1
        o["run_id"] = f"{o['history']}_{o['group']}{o['round']:02d}"
    return order


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--godot", required=True)
    ap.add_argument("--baseline", required=True)
    ap.add_argument("--candidate", required=True)
    ap.add_argument("--mode", choices=["U", "L"], required=True)
    ap.add_argument("--runs", type=int, default=10)
    ap.add_argument("--histories", default="H1,H2,H3,H4,H5,H6")
    ap.add_argument("--seed", default="hud-s0")
    ap.add_argument("--out", required=True)
    ap.add_argument("--timeout", type=int, default=600)
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    roots = {"B": os.path.abspath(a.baseline), "C": os.path.abspath(a.candidate)}
    driver = DRIVERS[a.mode]
    hashes = {g: sha256_file(os.path.join(r, driver)) for g, r in roots.items()}
    if hashes["B"] != hashes["C"]:
        print(f"ABORT driver differs between trees: {hashes}")
        return 2
    os.makedirs(a.out, exist_ok=True)
    lock = os.path.join(a.out, "RUNNING.lock")
    if os.path.exists(lock):
        print(f"ABORT lock present: {lock}")
        return 2
    open(lock, "w").write(str(os.getpid()))
    order = plan(a.runs, a.histories.split(","), a.seed)
    header = {"mode": a.mode, "driver": driver, "driver_sha256": hashes["B"], "roots": roots, "godot": a.godot,
              "runs_per_group": a.runs, "histories": a.histories.split(","), "seed": a.seed, "plan": order}
    with open(os.path.join(a.out, "plan.json"), "w", encoding="utf-8", newline="\n") as fh:
        json.dump(header, fh, indent=1)
    results = []
    try:
        for o in order:
            root = roots[o["group"]]
            out_json = os.path.join(a.out, o["run_id"] + ".json")
            log = os.path.join(a.out, o["run_id"] + ".log")
            cmd = [a.godot, "--headless", "--path", root, "--script", "res://" + driver, "--",
                   f"--history={o['history']}", f"--output={out_json}"]
            t0 = time.time()
            with open(log, "wb") as lf:
                try:
                    rc = subprocess.run(cmd, stdout=lf, stderr=subprocess.STDOUT, timeout=a.timeout).returncode
                except subprocess.TimeoutExpired:
                    rc = "timeout"
            dt = round(time.time() - t0, 2)
            rec = dict(o, cmd=cmd, exit=rc, seconds=dt, output=os.path.basename(out_json), log=os.path.basename(log),
                       output_exists=os.path.exists(out_json))
            results.append(rec)
            print(f"{o['seq']:4d} {o['run_id']:<10} exit={rc} {dt:6.1f}s", flush=True)
            with open(os.path.join(a.out, "runs.jsonl"), "a", encoding="utf-8", newline="\n") as fh:
                fh.write(json.dumps(rec) + "\n")
    finally:
        os.remove(lock)
    bad = [r for r in results if r["exit"] != 0 or not r["output_exists"]]
    print(f"CAMPAIGN mode={a.mode} runs={len(results)} failed={len(bad)}")
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
