# 在同一个 PR 上连续修复 CI 与评审问题

`tools/lead_campaign.py` 跟进已有的同仓主题分支。每轮从已核对的提交读取一次失败或一条评审，交给 [Benny](benny.md) 复现、修复和独立复核，再在全新的检出中接续下一轮。它不创建 PR、不发评论、不点通过、不合并、不发布。原有 [单次跟进](lead.md#从失败检查到修复) 入口继续可用。

需要在 GitHub 回复评审时，主对话先[了解目标社区的交流习惯](delivery.md#了解目标社区的交流习惯)。核实意见指向的提交和改后的实际行为，在原线程逐项回答。推送修复的授权不包含发评论。

## 启动与授权

在有 Git、已登录的 GitHub CLI 和 Python 3.12 的主机上运行。准备可信的本地检出、应用映射和仓外私人目录。`checkout` 的 HEAD 是本次授权的初始 PR 头，`origin` 的推送地址必须是该仓的 GitHub HTTPS 地址。`map` 指向 [Benny 应用映射](benny.md)，只列出允许处理的文件。以下示例只读 GitHub，要求事先提供实际仓库、PR 编号、主题分支名、检出、映射、检查名与评审者账号。

```sh
work=$(mktemp -d)
initial=$(git -C "$checkout" rev-parse HEAD)
follow_pr() {
  python3.12 -IB tools/lead_campaign.py \
    --repository "$repo" --pr "$number" --branch "$topic" --head "$initial" \
    --repo "$checkout" --map "$map" --out "$work/campaign" \
    --inspect-draft --check "$check_name" --reviewer "$reviewer" \
    --max-pushes 3 "$@"
}
follow_pr
```

- `--inspect-draft` 允许检查草稿。未提供时草稿会停下。默认最多指定一个 `--reviewer`，省略时仅接受 CI 触发的修正。
- 获准使用已有 Codex CLI、应用运行环境和模型额度后执行 `follow_pr --codex`。通过复核的本地补丁会停在 `ready_for_review`。报告、代码、历史与测试输出将发送给隔离的 Codex 工作进程。先确认这些材料能交给该模型。
- 获准更新该主题分支且核对 Actions 预算后，可执行 `follow_pr --codex --push --polls 30 --interval 20 --watch-reviews`。默认一轮观察。持续观察时只要还在等待检查就会继续，`--watch-reviews` 还允许在检查通过且仍有修正次数时等待新评审。每次运行最多 1440 轮，间隔 10 到 3600 秒，默认 30 秒。主机或进程停止后需从同一目录重新启动。
- `--max-pushes` 是同一目录整个任务的推送尝试上限，默认 1，允许 1 到 8。一次推送可能触发多个工作流，需按仓库实际配置另外核算 Actions 次数和费用。`--reworks`、`--replacements` 分别允许失败补丁重做和已确认失败的执行者替换，默认均为 0，最多各 2 次。首次运行即固定这三项。

## 默认接受的反馈

**CI 失败**时，只接受指定提交、指定名称、GitHub Actions 返回的唯一失败检查。该检查须有一条标题为 `Poteto regression`、级别为 `failure`、路径在应用可编辑清单内的有效注解。消息写清输入、实际现象和预期。检查缺失或仍在运行时不会误判已通过。

**评审修正**只在 CI 通过时处理。指定账号在当前提交上提交一次 GitHub PR Review，选择 Comment，正文第一行必须精确为 `Poteto regression`。普通会话留言和行内评论不会派工。下面的文本展示一种有效格式。

```text
Poteto regression
输入 pack:7 后显示 $2。每开始一包六件收费 $2，应显示 $4。pack:1 仍应显示 $2。普通数量和运费结果保持不变。
```

内容只作为故障材料。旧提交的评审不会在下一轮重复生效。存在未解决的评审线程、仍有效的修改要求、多条同时命中的评审，或失败 CI 与已标记评审冲突时，返回 `review_required`。评审历史达到 100 条时停止处理。检查和评审均会在推送前复查。

## 可选的 CI 诊断与普通评审

需要扩展上述范围时，在首次运行前将示例最后一行 `follow_pr` 换成以下命令，续跑时保留相同开关和账号。两项可分开启用。此例仍只观察 GitHub。

```sh
follow_pr --ci-diagnostics --review-feedback --reviewer "$second_reviewer"
```

- `--ci-diagnostics` 要求只有一项失败且没有检查仍在运行。优先使用原有标记注解。没有匹配标记时，读取映射中可编辑文件或辅助文件的失败注解。两条路径都拦截疑似敏感消息。没有可用路径上的失败注解时，核对 Actions 作业、运行编号、检查和提交，再读取最多 8 MiB 日志。只提取经过过滤的诊断，须同时找到映射内位置和失败迹象，最多 60 行、4000 字符。诊断可能包含项目内容，启用模型前先确认可外发范围。
- `--review-feedback` 允许重复指定 `--reviewer`，共 1 到 10 个账号。接受当前提交上的普通 PR Review 和未解决的行内意见，不读取 PR 会话留言。同一作者随后批准当前提交，之前的普通意见就不再派工。不同意见冲突或批准后仍有未解决的旧线程时转人工处理。
- 行评必须来自授权的父评审，指向当前提交中可编辑文件的新侧行。每份评审最多对应一个未解决线程，线程中只能有一条评论。过期、已有讨论或无法核实归属时停止。CI 通过但仍有未解决线程或要求修改时，即使提供 `--push` 也只允许在本地生成待复核方案。

## 复查与续跑

对评审发起的修复，若独立审核明确拒绝且设置了 `--reworks`，下一轮会得到原提案和反例。新补丁须有实际变化，仍需独立审核和本地重放。再次提出已拒绝的同一改动返回 `unchanged_rejection`，不再征求通过票。

- 始终使用**最初**的检出、`--head` 和同一 `--out`。首次输出目录应为空或不存在。保留绑定文件、各轮检出、补丁和证据。每轮在 `round-XX/checkout` 独立复制 Git 对象，既不切换原检出，也不更新原索引。只允许推送经过复核的单父提交，禁止默认分支、跨仓分支和工作流改动。
- `latest.json` 保存最近一次结果，`events.jsonl` 记录观察历史。每轮的 `selection.json` 固定报告来源和原文，`monitor/cases/` 保存复现、对照和重放证明。目录含源代码与评审内容，应设为私人目录。
- `pending` 表示还需等待远端结果，刚推送成功也会返回这一状态。`draft_green` 仅代表草稿的检查通过。`budget_exhausted` 表示有待修正的问题但已达到推送上限。出现 `head_changed`、`needs_reconciliation` 或 `blocked` 时先核对远端提交与各轮 `intent.json`。发送前即占用一次预算，响应不明也不重推。若远端已接受该提交，原命令能按已记录的直接子提交续跑。不要换新目录重发。
- 通过 `touch "$work/campaign/STOP"` 停止后续派工。工具在下一轮、派发执行者和推送前检查此文件。已经发出的请求不受影响。确认现场后移除该文件并用原命令继续。

## 离线回归

```sh
python3.12 -IB -m unittest discover -s tests -p 'test_lead_campaign*.py' -v
python3.12 -IB tests/test_lead_feedback.py -v
```

回归使用临时 Git 仓库和真实提交对象，替换 GitHub、推送、模型与应用执行接口，覆盖连续两轮 CI 故障、通过后再修正评审、预算持久化、推送超时、人工插入提交和撤回意见等情况。
