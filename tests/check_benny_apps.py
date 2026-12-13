"""Replay two known defects with fixed worker replies, real apps and real evidence."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import benny_case as case


def steps(value):
    return json.dumps([{"op": "fill", "selector": "#qty", "value": value},
                       {"op": "click", "selector": "#apply"}])


def check(driver, output):
    web = driver == "web"
    project = ROOT / "examples/feedback" / driver / "project.json"
    ref = case.read(project)["editable"][0]
    call = lambda *args: case.process(case.parse(list(args)))
    result = call("investigate", "--text", "每本 $7，输入 12 本只显示 $7，应为 $84。",
                  "--map", str(project), "--out", str(output / driver))
    path = Path(result["case"])
    value = "qty.value" if web else "quantity"
    for stage, answer in [
        ("triage", dict(kind="bug", gate="open", area=ref, reason="Quantity is truncated",
                        stdin=steps("12") if web else "12", control_stdin=steps("2") if web else "2",
                        wrong_signal="$7", expected_stdout="$84" + ("" if web else "\n"))),
        ("repair", dict(decision="repair", cause="Reads first digit", evidence="12 is treated as 1",
                        edits=[dict(path=ref, old=value + "[0]", new=value)])),
        ("review", dict(decision="approve", evidence="All digits used; control unchanged",
                        risk="Only positive whole quantities covered")),
    ]:
        assert result["status"] == "awaiting_" + stage, result
        case.save(path / (stage + ".json"), answer)
        result = call("continue", str(path))
    assert result["status"] == "ready_for_review", result
    assert call("replay", str(path))["status"] == "replay_passed"
    for label, price in [("before", "$7"), ("after", "$84")]:
        evidence = case.read(path / (label + ".json"))
        assert [s["stdout"].strip() for s in evidence["symptom"]] == [price, price]
        assert evidence["control"]["stdout"].strip() == "$14"
        assert evidence["suite"]["exit"] == 0
    print(driver, "replay_passed", path, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("driver", choices=["node", "web"])
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    check(args.driver, args.out.resolve())
