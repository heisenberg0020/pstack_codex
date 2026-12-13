# 从功能需求得到可重放的本地补丁

把需求写成自然语言，附上代表新行为和原有行为的输入、完整预期输出。对话负责人先核实需求、样例和获准修改的文件，再派工。程序只接受 [Benny 的 Python 或 Node 命令行清单](benny.md#换一个项目)。执行入口和原测试均来自受信任的基线。需求文件不能指定命令。

## 用购物车样例试跑

在仓库根目录运行。使用 Python 3.12 或更新版本、Node 和可用的本机隔离环境。清单内的文件须与所选提交一致。

```sh
work=$(mktemp -d)
cat > "$work/task.json" <<'JSON'
{
  "task": "支持以加号分隔的数量清单。按完整十进制数量求和，每件 7 美元。保留单一数量的用法。",
  "examples": [
    {"stdin": "2+12\n", "expected_stdout": "$98\n"},
    {"stdin": "4\n", "expected_stdout": "$28\n"}
  ]
}
JSON

python3.12 -IB tools/lead_feature.py --repo "$PWD" --commit "$(git rev-parse HEAD)" \
  --map examples/feedback/node/project.json --input "$work/task.json" --out "$work/run"
```

`--out` 必须是新目录。输入包含 1 至 8 个互异样例。每个样例要求退出码 0、错误流为空，标准输出逐字匹配，包括末尾换行。至少一项在基线上尚未满足。

## 让提案和评审分开执行

默认不调用模型。出现 `awaiting_proposal` 时，让独立执行者只读输出指向的 `request`，按其中的 schema 写 `response`。运行下方命令。出现 `awaiting_review` 时，另派一名独立评审，使用自己的请求和答复文件。评审看到原需求、源码、实际差异和前后结果。完成后再执行一次同一命令。

```sh
python3.12 -IB tools/lead_feature.py --continue "$work/run"
```

已获数据和费用授权时，可在首次执行或继续时加 `--codex`。程序为剩余阶段各启动一次全新只读 Codex CLI 会话。发给模型的材料包括需求、映射内源码、测试和实际运行结果。先去掉无关数据和密钥。启动标记保留在本机，退出状态不明时不自动重试。手动派工时由负责人确认执行者独立。

## 核对结果和重放

看 JSON 的 `status`。只有 `ready_for_review` 会交付 `candidate.patch`。对照 `before.json`、`after.json`、`review.json` 和 `report.json` 检查样例、原测试、剩余风险和补丁摘要。保持检出不变，使用自己创建的案例目录重放。

```sh
python3.12 -IB tools/lead_feature.py --replay "$work/run"
```

`replay_passed` 表示从冻结提交重建修改、重新执行原测试及所有样例后，仍匹配原始证据和导出补丁。重放不调用模型。程序不改工作树、不推分支、不发消息。

| 状态 | 处理 |
| --- | --- |
| `already_satisfied` | 基线已通过全部样例。核实是否遗漏了想要的行为。 |
| `baseline_failed` | 原测试失败或未发现测试。先检查应用清单和基线。 |
| `declined`、`rejected` | 查看提案者或独立评审给出的原因。 |
| `regression`、`acceptance_failed` | 原测试结果改变或新增样例未通过。检查前后输出。 |
| `blocked` | 检查标准错误。输入、提交、证据、依赖或隔离环境不符合要求。 |

用 `python3.12 -IB tests/test_lead_feature.py -v` 离线验证。测试使用固定的模型答复，实际运行 Node 购物车和重放。若宿主禁止启动隔离环境，检查测试输出中的跳过原因。
