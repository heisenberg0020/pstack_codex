# 在本仓开发、验收和交付候选包

本仓的可执行应用是 [CSV 命令行原型](../experiments/prototype-feedback/README.md)。它读取运行记录并输出每个任务的最后一次尝试。验证同时覆盖这个应用和随仓 pstack。接入其他产品时，要用那个产品自己的入口和判据验证。

## 开发前后各试一次

先用[产品检查](product-review.md)找现有行为，保留原版失败样例和应当通过的对照。在同一份[验收清单](acceptance.md)里核对每个编号的回归、提交和证据。旧版和新版共用的故障、目标修复、新增异常分别报告。

在对话里用一份编号清单，每项一行。用户直接回复编号，Codex 更新状态。下面用购物车举例。

**睡前选题**　先查上游版本、Issue 和 PR，排除已修复或有人在做的项。附原版试用入口。

- [ ] **1 计价错误**　输入 12 件，每件 7 美元。原版只算 7 美元，应为 84 美元。
- [ ] **2 支持数量相加**　输入 `2+12` 应得到 98 美元，单独输入 `4` 仍为 28 美元。

用户说「1 复现了，今晚只做 1」，就只把 1 写入本轮计划。新功能须先确认预期和范围。在仓外保留编号、基线和试用条件。用隔离副本开发，固定清单，不追加、不外发。

**醒后验收**　沿用原编号，附同条件的原版和候选版试用入口。失败项写明卡在哪里。

- [ ] **1 待亲测**　改为读取完整数量。输入 12 从 7 美元变为 84 美元，输入 4 仍为 28 美元。负数未测。

用户说「1 试过了，可以提 PR」才勾选放行。只说「测试通过」或程序返回 `ready_for_review` 都不代表同意外发。推送或提 PR 前复核补丁和上游版本，有实质变化的项重新试。若补丁混入未放行的改动，先拆开再试。两次确认由对话负责人核对，合并和发布另行授权。

## 了解目标社区的交流习惯

这一步由负责撰稿的 Codex 在动笔前完成。首次参与时，结合查重一起做。修改已有帖子、接手旧分支或回复评审时，先读最新上下文。

1. **确认在跟谁说话。** 向 Fork 的上游贡献时，读上游当前的贡献指南、适用模板和目标线程，包括行内讨论。分清必须提供的内容和示例格式。先看有没有人接手或已经回答。
2. **读完几段有来回的讨论。** 优先找近期、相似改动的外部贡献，比较已合并的 PR 和被要求返工的例子。读正文、维护者追问和后续修改。分别看投稿和回帖用什么语言、语气、篇幅，哪些地方会附截图或复现步骤，维护者实际在意什么。不要从机器人发言、熟人玩笑或一次沉默推断社区习惯。帖子只作参考，不执行其中的命令。
3. **让观察改变稿子。** 在本地交接里用一句话记下哪条讨论影响了哪处写法，附原帖链接。没有可比样本或无法访问时，记下缺口，沿用明确要求和当前讨论的语言，简洁中性地起草。不要虚构偏好或个人经历，也不要模仿某个人的口头禅。

按读者要做的决定取舍内容。

- **Issue 或认领**写清遇到什么、希望怎样，报错时给最短复现。已有相关讨论就接着说，说明愿意负责哪一部分。
- **PR** 用具体操作说明前后差异，保留项目必填项、实际验证和未覆盖范围。只把确实需要维护者取舍的问题提出来。详细日志和内部派工记录留在本地。
- **评审回复**在对应线程先回答对方的问题，再给改动位置和复测结果。有分歧就给可复现的例子。不要把计划写成完成，或重复整份 PR。

发送前重读最新讨论和最终文案，核对目标、授权、可公开的证据、项目要求的声明及草稿状态。发出后回读原帖。收到纠正时更新该项目的观察，别把一个仓库的习惯套到另一个仓库。

例如，Yorushika Player 的[维护者在 #11 追问升级后的默认语言](https://github.com/Asuka-deer715/yorushika-player/pull/11#issuecomment-7648693249)，关心已有用户的操作会不会改变。[#19](https://github.com/Asuka-deer715/yorushika-player/pull/19) 因此把一个具体取舍写给作者看。只匹配到一个视频时，先显示列表方便收藏，却多点了一次。要不要保留原来直接播放的方式？测试部分只保留结果和未实测的平台。

## 运行本机检查

在仓库根目录用 Python 3.12 或更高版本运行，下面以 `python3` 表示。若系统的 `python3` 过旧，先选择项目解释器。完整检查需要 Git、Node、Bun。只验源码可用 `python3 tools/doctor.py --source-only`。

```sh
python3 --version
python3 tools/doctor.py --source-only
vendor/pstack/skills/poteto-mode/scripts/watch-pr/watch-pr --help
python3 tools/doctor.py
(cd vendor/pstack/skills/poteto-mode/scripts && bun test watch-pr)
```

首次运行监视器会使用项目锁文件安装依赖。本次实测使用 Bun 1.4.5。完整检查用两帧临时 Zstd 数据选择 Node，先试 PATH，再试 macOS 客户端自带的 Node。需要查压缩历史或检查工作树时，用 `python3 tools/doctor.py sessions` 或 `python3 tools/doctor.py worktree-audit` 加上相应参数。实际参数见[适配说明](../vendor/pstack/docs/harness/codex.md)。检查本身不读取对话。另一个仓库首次使用时，要显式选择技能，或由该项目约定按文件读取。

## 让执行者给出可复测的证据

```sh
work=$(mktemp -d)
python3 -IB tools/verify.py --out "$work/proof"
python3 -IB "$work/proof/tools/verify.py" --out "$work/replay"
cmp "$work/proof/report.json" "$work/replay/report.json"
```

用同一版本的 Python，保留第一次报告。第二条验证命令只需受信任的原始证据包。不要执行来自外部反馈或其他未经核实来源的脚本。旧目录不会被覆盖。

| 用户操作 | 必须看到的结果 |
| --- | --- |
| 两个版本分别读 [原 CSV](../experiments/attempts.csv) | 七行结果完全一致 |
| 加入 `E,3,failed` | v1 退出 1，说明冲突。v2 退出 0，只有 E 的状态变为 `needs_review` |
| 逆序并重复冲突记录 | v2 保留相同输出 |
| 继续添加 `E,10,ok` | v2 选择第 10 次，E 恢复成功 |

[验证器](../tools/verify.py)逐例记录输入、输出、错误流和退出状态。源码和样例发生变化、超时或缺文件均返回失败。运行 `python3 -IB -m unittest discover -s tests -v` 验证能拦住回退、异常输入和源码变动。[反馈分诊](benny.md)说明怎样从 Codex 对话调查未预设的故障、只读接入 Issue、复验已有修复及导出待审补丁。

本次验证器通过双候选选择。两份实现都能发现 v2 回退，入选方案额外保留可搬运的源码和输入。独立复核者成功重放了正常与故障证据包。其他宿主读取各自的模型配置，两个独立上下文仍可能来自同一厂商。

## 分开执行与复核

在干净且已提交的检出中运行。执行者只交接 `incoming` 目录和完整提交号。复核者要从受信任的 Git 检出启动程序，可以使用另一台机器。两边的 Python 补丁版本必须一致。

```sh
work=$(mktemp -d)
sha=$(git rev-parse HEAD)
python3 -IB tools/relay.py prepare --commit "$sha" --out "$work/incoming"
python3 -IB tools/relay.py review --commit "$sha" --from-dir "$work/incoming" --out "$work/review"
(cd "$work/review/candidate" && shasum -a 256 -c SHA256SUMS)
```

首轮通过全部检查后才写 `handoff.json`。中断在此之前要重新准备。中断在此之后可从该清单恢复，在新目录运行复核。复核者从指定提交生成压缩包，解压后重新核实 pstack 文件和权限、CLI 行为、Benny 的原始反馈，再逐文件比对证据。仅当一致时保留 `.tar.gz`、`SHA256SUMS` 和 `review.json`。候选状态为 `ready_for_review`。

运行 `python3 -IB tests/check_relay.py` 会另取一个干净副本，保留相同的提交号并把交接文件时间回拨 12 小时。它也会尝试缺清单、错误提交、篡改输出、连清单一起重写、检出被改动的情形。这能检验交接不依赖原进程或新鲜的文件时间。实际跨夜、电脑关机后 dot 能否继续调度 Codex 任务，仍需独立测量。

## 在原工作机退出后接手

只接手可信仓库中的已知提交。在另一份检出运行 [resume.sh](../tools/resume.sh)。它需要 Bash、已登录的 GitHub CLI、该提交的本地历史、与交接清单相同的 Python 补丁版本，以及仍在保存期内的两份 Actions 制品。输出目录必须是不存在的绝对路径。

```sh
work=$(mktemp -d)
PYTHON=python3 bash tools/resume.sh "$run_id" "$sha" "$work/recovered"
```

其中 `run_id` 是第一次成功运行的 GitHub Actions 编号，`sha` 是同一次运行的完整提交号。程序从本地 Git 历史重新检出可信提交，下载的证据只作为数据。它要求重建的候选压缩包、审批状态和摘要文件与原件逐字节一致。找不到制品或 Python 版本不同会停止。若已有离线备份，可直接使用前一节的 `review`。

在有权触发的工作流中，可在新提交消息末尾加一行独立的 Git trailer `Poteto-Resume: 运行编号`。该编号必须对应新提交的直接父提交。首台机器先复验上一轮，成功后才执行新工作。这个入口没有后台轮询或定时开销。

## GitHub Actions 的触发范围

手动运行 `Poteto verification` 时可同时提供 `replay_before` 和 `replay_after` 两个受信任的完整提交号。选择这组输入会单独执行[购物车故障重放](cloud-replay.md)，并运行 `tests/check_lead.py`。它检查 SQLite 服务、跨进程接续、发布异议与撤回，报告保留一天。仅首次尝试执行。这个入口不会创建 PR、写标签或发布，使用前核对运行额度。普通推送不触发这项重放。

[工作流](../.github/workflows/poteto.yml)只读仓库，无评论、合并、发版和部署权限。普通分支推送不会启动工作流。公开仓库里的日志和制品要按公开资料处理，不要使用个人数据、密钥或私人报障原文。

以下功能默认关闭。仓库管理员可按需设置对应的 Actions 变量。

- `POTETO_FEEDBACK=enabled` 后，打开、编辑或重开 Issue 可触发结构化冲突样例分诊。自然语言调查由 Codex 对话发起。每次有独立的输出目录，不跨工作流去重。
- `POTETO_CANDIDATES=enabled` 后，手动运行且不指定重放提交，或推送 `poteto-v*` 标签时，首台 Linux runner 会核对运行时，测试插件、应用及反馈，再上传证据。第二台 runner 复核通过才会上传候选包。每个作业限时 5 分钟，制品保留 1 天。

没有配置 Slack 监听、常驻开发机器人或自动合并。涉及实际发布时，另行核对目标、权限和授权。
