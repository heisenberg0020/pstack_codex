import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools"))
import benny_intake

repo = "heisenberg0020/pstack_codex"
source = benny_intake.inbox_source("cart.txt")
assert source == "local://inbox/cart.txt"
report = benny_intake.normalize("one", repo=repo, source=source)
assert report["source"] == source and report["gate"] == "open"

for invalid in ("local://inbox/../cart.txt", "local://inbox/a b.txt", "local://inbox//cart.txt"):
    try:
        benny_intake.normalize("one", repo=repo, source=invalid)
    except ValueError:
        continue
    raise AssertionError(f"Accepted invalid source {invalid!r}")
print("OK")
