"""Regenerate tests/fixtures/plan_canonical.* (shared with the TS web verifier)."""
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "tests"))
from test_plan import FAMILIES, FIX, REGISTRY  # noqa: E402
from quantsnare.plan import canonical_json, make_plan, plan_hash  # noqa: E402

p = make_plan(7, REGISTRY, random.Random(2027), FAMILIES)
(FIX / "plan_canonical.json").write_text(p.model_dump_json(indent=2) + "\n", "utf-8")
(FIX / "plan_canonical.bytes.txt").write_bytes(canonical_json(p))
(FIX / "plan_canonical.sha256").write_text(plan_hash(p) + "\n", "utf-8")
print(plan_hash(p))
