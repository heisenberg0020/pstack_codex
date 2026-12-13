# 用 Benny 修复命令行性能问题

在受信任的 Python 或 Node 项目中，用原有的 `investigate`、`continue` 和 `replay` 处理“结果正确，运行太慢”的反馈。项目负责人在[应用清单](../examples/feedback/performance/project.json)里设定 `performance`。没有这项配置时，性能问题只分诊。Web 项目不接受这项配置。

## 离线试跑

从包含示例的提交运行。需要可用的 Benny 沙箱，macOS 使用 sandbox-exec，Linux 使用 bubblewrap。第一条命令使用固定分诊、修复和评审回复，实际运行示例、生成待审补丁并另起进程重放。它不调用模型，不改检出。第二条命令用受控时钟测试阈值和异常情况。

```sh
python3.12 -IB tests/check_benny_performance.py --out "$(mktemp -d)/cases"
python3.12 -IB -m unittest discover -s tests -p 'test_benny_performance.py'
```

在真实对话中按 [Benny 的独立派工规则](benny.md)回答三个请求。分诊者选择 `kind=performance`，提供慢输入、逐字正确的标准输出和不同的正常输入，`wrong_signal` 留空。只有真正报错的功能缺陷才走原有错误输出匹配。

```sh
python3.12 -IB tools/benny.py investigate --map examples/feedback/performance/project.json \
    --text '统计 10000 个编号的相同有序对很慢，应输出 20000。普通输入 5 应继续输出 5。'
```

## 设定判据

| 清单字段 | 示例 | 含义 |
| --- | ---: | --- |
| `samples` | 5 | 每个版本每个输入测 3、5、7 或 9 次 |
| `min_baseline_ms` | 150 | 初测与成对复测的原版慢输入中位数都须达到的毫秒数 |
| `max_after_ms` | 120 | 修复后慢输入中位数的上限，单位为毫秒 |
| `min_speedup` | 2 | 原版与修复版慢输入中位数之比的下限，要求大于 1 |
| `max_control_ratio` | 2 | 修复版与原版对照中位数之比的上限，要求至少为 1 |

每次从新的临时副本启动独立沙箱。耗时覆盖复制、启动、程序和清理，不含独立测试套件。初始值保存在 `before.json`。修复后每轮交换原版和修复版的先后顺序，`after.json` 的 `paired_baseline` 与 `timing` 分别保留两边的逐次耗时和中位数。每次输出都必须稳定，慢输入要精确命中预期，对照和测试结果须与原版相同。未复现、回退或未达标时不导出补丁。

重放使用同一提交和补丁重新计时，按同一组阈值独立判断，保留原始评审记录。跨机器复验时机器速度和启动开销会影响是否达标。检查原始离散程度，再判断差异是否可信。

## 样例结果

2026 年 12 月 13 日在独立临时仓库运行[合成样例](../examples/feedback/performance/count.py)。单独的 cProfile 诊断显示 10000 次列表计数耗时 0.308 秒，整个脚本耗时 0.310 秒。固定修复改为一次计频后累加频数的平方。完整沙箱交替测量各 5 次，慢输入中位数从 350.13 毫秒降到 41.66 毫秒，范围分别为 346.75 至 353.64 和 37.38 至 41.89 毫秒。对照中位数为 41.61 和 41.57 毫秒。两种输入仍输出 20000 和 5，原测试和离线重放均通过。此结果只说明该样例在本机通过预设判据。
