"""Reproduce the v1-vs-v2 table of the detector v2 report (no network).

v1's features.py is gone from the tree, so pass a copy of it (from the commit before v2):

    git show df074b1:subnet/quantsnare/miner/features.py > /tmp/features_v1.py   # on the host
    uv run python scripts/compare_detector_v1.py --v1-features /tmp/features_v1.py \
        [--data scripts/calibration_data] [--blind DIR]

v1 side: v1's features, v1's labels (plants 1, controls 0 with weight 3, fp4 controls included,
targets excluded), lambda picked by LORO on those labels over calibrate_reference.LAMBDAS, then
leave-one-round-out P scored under the v2 labels and metrics. v2 side: exactly what
`calibrate_reference.py --refit` reports. Both sides use the same rows and the same metric code.
With --blind, both full fits are also scored on the blind rounds (never fitted). Prints JSON.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import calibrate_reference as C

from quantsnare.miner import features as F2
from quantsnare.miner.reference import p_mutated


def load_v1(path: str):
    # a module inside quantsnare.miner, so v1's relative import (..protocol) resolves
    spec = importlib.util.spec_from_file_location("quantsnare.miner._features_v1", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def label_v1(meta: dict) -> tuple[float, float] | None:
    if meta["role"] == "plant":
        return 1.0, 1.0
    if meta["role"] == "control":
        return 0.0, C.CONTROL_WEIGHT
    return None


def with_features(rounds: list[dict], mod) -> list[dict]:
    return [dict(d, feats=mod.round_features(d["spec_obj"], d["resp_obj"].results)) for d in rounds]


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--v1-features", required=True, help="a copy of v1's quantsnare/miner/features.py")
    ap.add_argument("--data", default=str(C.DATA))
    ap.add_argument("--blind", help="withheld rounds to score both full fits on (never fitted)")
    args = ap.parse_args(argv)
    f1 = load_v1(args.v1_features)
    names1 = list(f1.FEATURES)
    rounds = C.load_rounds(Path(args.data))

    r1 = with_features(rounds, f1)
    train1 = C.rows(r1, label_v1)
    for r in train1:  # under v1's labels an fp4 control is a control
        r["kind"] = "plant" if r["y"] == 1.0 else "control"
    lam1, _ = C._choose_lambda(train1, names1)
    data1 = C.rows(r1)
    v1 = {"lambda": lam1, "loro": C.metrics(data1, C.loro(data1, lam1, names1, train1))}

    data2 = C.rows(rounds)
    lam2, _ = C._choose_lambda(data2, F2.FEATURES)
    v2 = {"lambda": lam2, "loro": C.metrics(data2, C.loro(data2, lam2))}

    if args.blind:
        blind = C.load_rounds(Path(args.blind))
        m1, m2 = C.fit(train1, lam1, names1), C.fit(data2, lam2)
        b1, b2 = C.rows(with_features(blind, f1)), C.rows(blind)
        v1["blind"] = C.metrics(b1, [p_mutated(r["f"], m1) for r in b1])
        v2["blind"] = C.metrics(b2, [p_mutated(r["f"], m2) for r in b2])
    print(json.dumps({"v1": v1, "v2": v2}, indent=1))


if __name__ == "__main__":
    main()
