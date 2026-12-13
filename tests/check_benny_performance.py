"""Exercise the local performance CLI with fixed worker answers, no network or model."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = Path("examples/feedback/performance")
REPORT = "统计 10000 个编号的相同有序对很慢，应输出 20000；普通输入 5 应继续输出 5。"
REPLIES = {
    "triage": dict(kind="performance", gate="open", area="matching_pairs", reason="完整结果正确但运行慢",
                   stdin="10000\n", expected_stdout="20000\n", control_stdin="5\n", wrong_signal=""),
    "repair": dict(decision="repair", cause="每个编号都扫描整个列表", evidence="列表计数为二次复杂度",
                   edits=[dict(path=str(EXAMPLE / "count.py"), old="return sum(ids.count(key) for key in ids)",
                               new="from collections import Counter\n    return sum(n * n for n in Counter(ids).values())")]),
    "review": dict(decision="approve", evidence="每个频数 n 贡献 n² 个有序对，包含自身，保留对照和测试",
                   risk="仅覆盖该 CLI 的给定输入和当前宿主机"),
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=ROOT)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    def cli(*command):
        raw = subprocess.check_output([sys.executable, "-IB", ROOT / "tools/benny.py", *command], timeout=120)
        return json.loads(raw)

    result = cli("investigate", "--repo", args.repo, "--map", args.repo / EXAMPLE / "project.json",
                 "--out", args.out, "--text", REPORT)
    folder = Path(result["case"])
    for role, answer in REPLIES.items():
        assert result["status"] == "awaiting_" + role, result
        with (folder / (role + ".json")).open("x", encoding="utf-8") as stream:
            json.dump(answer, stream, ensure_ascii=False)
        result = cli("continue", folder)
    assert result["status"] == "ready_for_review", result
    replay = cli("replay", folder)
    assert replay["status"] == "replay_passed", replay
    after = json.loads((folder / "after.json").read_bytes())
    assert after["symptom"]["stdout"] == "20000\n" and after["control"]["stdout"] == "5\n"
    print(json.dumps(dict(case=str(folder), status=replay["status"], original=after["paired_baseline"],
                          candidate=after["timing"], patch_sha256=result["patch_sha256"])))


if __name__ == "__main__":
    main()
