import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools"))
import benny_intake

filename = sys.stdin.readline().rstrip("\r\n")
try:
    benny_intake.normalize("one", repo="heisenberg0020/pstack_codex",
                           source=benny_intake.inbox_source(filename))
except ValueError as exc:
    if str(exc) != "Invalid local source":
        raise
    print("rejected")
else:
    print("accepted")
