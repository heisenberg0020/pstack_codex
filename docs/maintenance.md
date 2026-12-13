# Benny 持续维护与工程记忆

## 从一条反馈到长期回归

将报障原文放进仓外私有收件目录，一条一个 UTF-8 文本文件。也可以选用同仓标有 `benny` 的未关闭 GitHub Issue。已有单案操作见 [Benny](benny.md)。以下命令由常在线主机上的现有进程管理器或前台启动，需提前备好可信的检出、[应用映射](benny.md)和可运行的隔离环境。

```sh
umask 077
python3.12 -IB tools/benny_maintenance.py --repo "$checkout" --map "$map" \
  --inbox "$private/inbox" --out "$private/maintenance" \
  --limit 10 --interval 60 --polls 60 --max-polls 1440 --max-seconds 86400 \
  --memory "$private/history.sqlite"
```

默认不调用模型、不访问 GitHub、不推送。要读取 Issue，可加 `--github`，要求已登录且有只读权限。要让本机 Codex CLI 接手受信任范围内的材料，在已经授权时加 `--codex`。否则会在 `cases/` 生成请求，支持手动回答后续跑。模型提案、独立审核和复测都保留原始回执。监听器不会自动抓取分支或更新检出，项目更新由主机上已有的可信流程负责。

- 首次启动将检出、映射摘要、来源、返工和替补上限以及累计额度绑定到状态目录。单次运行最多观察 `--polls` 轮，重启后继续扣减 `--max-polls`。单一目录最多接收 `--limit` 份不同报告，内容改变算新报告。没有新任务也会检查提交。达到报告上限仍处理已接单任务。
- 可选的 `--max-seconds` 接受 1 到 2678400 秒。示例每次最多轮询 60 轮，首次启动满 24 小时后停止接单，停机时间也计入。续跑须保留原值，重启不会延长时限。到期后在下次检查时返回 `deadline_reached`，已启动的工作可能稍后才结束。模型费用需另行控制。
- `touch "$private/maintenance/STOP"` 可在下次轮询或派发前停下。已发起的执行不会被撤回。恢复前先检查 `latest.json`、`maintenance.json` 和 `events.jsonl`。锁禁止同一目录并发运行。没有明确退出回执的派工不会自动重发。等待答案时基线前移会标为 `stale`，旧答案不能用于新提交。
- GitHub 入口按页读取标签下的开放 Issue。满 100 条会停止，避免误用截断的列表。终态条目没有变化时最多复用 29 轮索引，每次实际处理仍核对内容、归属及已有修复。故障排查期间也保留原始来源，不把 Issue 转成无人认领的本地输入。

## 根因与复发

每轮自动修复前，Benny 会先汇总已复现的功能故障。相同提交、映射、对照和测试结果下，至少两个不同输入出现同一位置同类异常、相同整数偏差或相同长度的整数前缀截断时，`hypotheses.json` 会记录 `candidate`。每份报告仍须单独修复和复测。验证后，共用修复的组标为 `shared_fix`，出现不同修复则标为 `different_fixes`。

只收录复现、独立审核和离线重放均通过的功能故障。相同应用映射、相同基线、相同补丁摘要和完整修后文件摘要才进入同组。这里的“同根因”指同一改动实证解决了多份反馈。不同写法的等价修复或不同基线可能保留为两个组，不能从描述相似推断同因。每个症状仍保留独立的复现输入、对照和原测试。

检出 HEAD 变化时会检查原症状两次、对照与测试。原测试资源固定保留，资源变化时也要跑当前版本。修复前原有错误持续存在记为 `still_failing`，已确认修复后同样错误再次出现才记为 `recurrence`。输出变动、控制项异常或证据损坏记为 `unverified`，保留问题并继续处理其他案例。详见 `checks/`、`roots.json` 与 `followups.json`。

同一修复在同一提交复发只生成一个跟进项。仅当全组都是本地反馈、原应用文件完全相同且所有症状一起复发时，才会在临时副本用旧补丁重新验证所有症状与对照。通过后生成一份待审补丁，原工作区保持不变。应用映射有变化或某个案例尚无结论时，保留待调查状态。当前机制未自动判定性能问题的长期趋势。

## 工程记忆

[工程派工](lead.md)与[常在线服务](lead-service.md)默认在各自队列中维护 `.history.sqlite`。跨队列和 Benny 共用时指定相同的仓外 `--memory` 文件。按本机检出绝对路径的摘要分区，只有远端坐标的任务按仓库名摘要分区。换检出路径不会自动转移。每个项目保留最近 1000 条去重结果，派工时将最近 12 条摘要写入任务目录的 `lessons.json`。摘要仅含任务类别、修订号、结果、时间和证据摘要，不写入报告正文、代码或可执行命令。

同项目、同类别和配置按最近 10 条结果生成检查建议。一次故障后建议在一个提交上确认恢复。若多个不同提交出现故障，建议在两个不同提交上确认恢复。只有 QA 自动执行额外检查，首次通过后会从新归档再跑一次并校验两份证据。其他建议见 `lessons.json`。历史通过记录不能代替当前验收，记忆不会自动发送给模型。

```sh
python3.12 -IB tools/engineering_memory.py recall --repo "$checkout" --memory "$private/history.sqlite"
```

将 `recall` 改为 `forget` 可清除本项目的摘要和导入建议。原始证据、其他项目和已有任务目录会保留。

换设备或检出目录时，可手动转移本地尚待完成的检查建议。导出文件包含当前 HEAD、检查名、类别、配置摘要和剩余次数，不含历史记录或其他设备导入的建议。文件和数据库都要放在检出目录外。以下命令分别在两端运行。

```sh
# 源端，使用尚不存在的文件名，保存输出中的 sha256
python3.12 -IB tools/engineering_memory.py export --repo "$checkout" \
  --memory "$private/history.sqlite" --file "$private/checks.json"

# 接收端，复制文件并通过可信渠道取得 digest 后运行
python3.12 -IB tools/engineering_memory.py import --repo "$checkout" \
  --memory "$private/history.sqlite" --file "$private/checks.json" --sha256 "$digest"
```

接收端当前分支必须包含导出时的提交。重复导入同一提交、类别和配置不会增加次数。

## 验证

```sh
python3.12 -IB -m unittest discover -s tests -p 'test_maintenance.py'
python3.12 -IB tests/check_seven.py --commit "$(git rev-parse HEAD)" --out "$private/new-check"
```

第一项用本地 Git 仓和可复算的替身验证报障与审核边界，第二项用临时 Git 应用和真实 SQLite 结果验证重启、去重、额度与跨队列复测。
