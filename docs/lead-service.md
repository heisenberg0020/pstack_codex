# 在常在线主机上限时接单

`tools/lead_service.py` 复用[工程队列](lead.md)，从私有计划文件接新任务。适合有持久化磁盘的 Linux 或 macOS 主机。进程和完整检出都在该主机时，本机关机不影响它。此命令不会开通云资源、同步本机文件、建立 Dot 排程或安装后台服务。

## 准备一次值守

执行主机需要 Python 3.12、Git、可信检出以及各项检查依赖。用专用低权限账户，在私有持久化路径设置 `shift_root`，并将 `checkout` 指向该主机上的项目根目录。新开一班时创建空计划，恢复时保留整个目录。下例的初始化会拒绝覆盖已有目录。

```sh
umask 077
mkdir "$shift_root"
printf '%s\n' '{"tasks":[]}' > "$shift_root/plan.json"
```

在已部署的 Poteto 工具根目录执行。示例按香港时间指定固定截止点，最多派工 6 次，总共观察 1440 轮。请替换成实际获准的期限和限额。

```sh
python3.12 -IB tools/lead_service.py run \
  --plan "$shift_root/plan.json" --repo "$checkout" --out "$shift_root/state" \
  --until '2026-12-14T09:00:00+08:00' --max-tasks 6 --max-polls 1440 --interval 60
```

- 这是前台进程。可交给主机现有进程管理器运行，保留相同账户、检出、路径和参数。也可由已有定时器每次启动时加 `--polls 1`，只检查一轮即让出进程。连续运行的间隔为 30 至 3600 秒，空队列也计一次轮询。外部定时器的间隔由定时器控制。限额按同一输出目录累计，进程重启不重置。
- 默认不开模型、不访问 GitHub。使用已登录 Codex CLI 前须获准处理对应项目材料及模型额度，启动时加 `--codex`。如需检查 PR，另外指定 `--repository OWNER/REPO`。服务不开放自动推送、合并、发评论或发版。确需连续修正远端分支时，使用另行授权的 [PR 跟进命令](pr-campaign.md)。
- `--workers` 默认为 1，最多 4。同一检出串行。每次向队列提交执行者前，先记录一份派工额度。再次检查 PR、接续新答复、执行重放等重新派工都计入，等待人工答复时的空轮询不计。一次任务内部可有多个步骤，`--max-tasks` 不限制模型请求数、Actions 运行次数或费用。`--reworks` 与 `--replacements` 默认为 0，最多各 2。
- 记忆默认保存在该队列的私有 SQLite 库。需要跨队列复用时，首次运行指定同一个仓外 `--memory /private/path/history.sqlite`。首次启动绑定仓库、计划路径、授权、限额、截止时间、执行参数和记忆位置。之后只能改变单次进程的 `--polls`。

## 运行中入队

提交到主机上的同一个计划。新增文件可为一条任务对象，也可为带 `tasks` 数组的批次。字段和依赖见[任务表](lead.md#交给值守主机)。所有相对路径以计划文件所在目录为准。

```sh
python3.12 -IB tools/lead_service.py enqueue \
  --plan "$shift_root/plan.json" --input "$shift_root/new.json"
```

入队命令对计划加锁，校验完整依赖关系后原子替换。重复提交内容完全相同的任务不会加单。已入队的编号、提交、映射和输入不得替换或删除，修订需求应使用新编号及新文件。只允许指定检出，映射、反馈和审核文件须在该检出或计划目录内。增补的任务继承启动时的权限。

**只允许可信操作者写入计划和映射。** QA 映射可包含实际执行的命令，需事先检查。不要把 Issue、评审正文或模型回复直接当任务清单，不要向工作进程提供部署凭证。授权之外的主机网络和资源限制应在运行环境中设置。

## 停止与接续

```sh
touch "$shift_root/state/STOP"
```

每次轮询及每次派工之前检查停止标志、绝对截止时间和累计预算。等待时至多每 5 秒检查一次。已经在执行的任务可完成，硬性关停需由主机另行控制。正常暂停后，移除 `STOP` 并使用原参数恢复。

| 返回状态 | 含义 |
| --- | --- |
| `yielded` | 本进程观察轮次用完，保留剩余额度 |
| `paused` | 收到停止标志 |
| `deadline_reached` | 已到截止时间 |
| `task_budget_exhausted` / `poll_budget_exhausted` | 累计派工或轮询额度耗尽 |
| `needs_reconciliation` | 前一进程在一轮派工期间中断，存在未确认结果，禁止自动重派 |
| `blocked` | 检查权限、输入变动、占用锁和状态完整性 |

`state/service.json` 记录预算与当前轮已预留的任务，`state/events.jsonl` 记录派工和轮询，`state/latest.json` 保存上次退出结果。各任务执行状态和证据在 `state/queue/`。服务正常退出不代表所有任务验收通过。中断后对照 `queue/events.jsonl`、`queue/state.json` 和任务目录核实未确认工作，不要删除账本或直接换目录重派。

## 本地验证

```sh
python3.12 -IB -m unittest discover -s tests -p 'test_lead_service.py' -v
```

测试在临时 Git 仓库执行，覆盖独立进程重启、空计划增补、人工反馈接续、派工上限、截止、暂停、任务篡改与未知执行结果。无需真实云资源或模型额度。持续在线时长需在实际主机另外观察。
