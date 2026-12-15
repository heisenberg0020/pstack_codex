# pstack_codex

<p align="center">
  <a href="https://github.com/cursor/plugins/blob/main/pstack/docs/guide/02-poteto-mode.md">
    <img src="vendor/pstack/docs/guide/images/router.jpg" width="600" alt="在 /poteto-mode 站牌下，调度员把机器人派往故障修复、功能开发和问题调查三条轨道。" />
  </a>
</p>

<p align="center">
  <strong>在 OpenAI Codex 里使用 poteto 的 pstack 工程工作流。</strong><br />
  <sub>保留出错的输入和补丁，让下一位接手的人也能复测。</sub>
</p>

<p align="center">
  <a href="README.md">中文</a> · <a href="README_EN.md">English</a><br />
  <a href="vendor/pstack/"><img src="https://img.shields.io/badge/pstack-0.15.51-146c72.svg" alt="pstack 0.15.51" /></a>
  <a href="docs/delivery.md"><img src="https://img.shields.io/badge/Python-3.12%2B-326a94.svg" alt="Python 3.12+" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-397657.svg" alt="MIT" /></a>
</p>

<p align="center">
  <a href="#快速开始">快速开始</a> ·
  <a href="#工具索引">选择路径</a> ·
  <a href="#接入自己的项目">接入 Codex</a> ·
  <a href="#一次真实的桌面应用贡献">真实案例</a> ·
  <a href="#使用边界">验证范围</a> ·
  <a href="#深入了解">深入了解</a>
</p>

> **第一次用？** 想先看看复测结果，可以直接跑下面的离线示例。想让 Codex 动手修一个 bug，可以跳到[购物车示例](#接入自己的项目)。

这是一个独立维护的社区项目，基于 Lauren Tan（[@poteto](https://github.com/poteto)）的 [pstack](https://github.com/cursor/plugins/tree/main/pstack) 和随仓的 [Codex 适配版 0.15.51](vendor/pstack/)。你可以把需求交给 Codex 拆分和派工，也可以让它调查报障、比较两份实现，或跟进一次 PR 的测试失败和评审意见。

## 快速开始

一份 CSV 记录了七个任务的运行结果。任务 E 的第 3 次尝试有两条记录，一条成功，一条失败。旧版程序遇到冲突就中断整批导出。新版会保留其余六项，把 E 标成 `needs_review`。

准备好 macOS 或 Linux、Git 和 Python 3.12 或更高版本。克隆完成后可离线运行，无需 Codex 账号、API 密钥或第三方 Python 包。如果你的解释器叫 `python3`，请把命令中的 `python3.12` 换成它。

```sh
git clone https://github.com/heisenberg0020/pstack_codex.git
cd pstack_codex

python3.12 -IB tools/doctor.py --source-only
work=$(mktemp -d)
python3.12 -IB tools/verify.py --out "$work/proof"
cat "$work/proof/v2-conflict.stdout"
```

两项检查都应输出 `PASS`。最后一条命令显示新版导出的全部七行结果。

```csv
job,attempt,status
A,1,ok
B,2,ok
C,1,failed
D,1,ok
E,3,needs_review
F,1,ok
G,2,failed
```

在同一终端、用同一版本的 Python 从证据包再跑一次。两份报告一致时，`cmp` 不输出内容，退出码为 0。

```sh
python3.12 -IB "$work/proof/tools/verify.py" --out "$work/replay"
cmp "$work/proof/report.json" "$work/replay/report.json"
```

想看旧版为什么退出，打开 `$work/proof/v1-conflict.stderr`。输入、两版源码和每次运行的输出都保存在 `$work/proof`。详见[原始反馈和两版实现](experiments/prototype-feedback/)。

## 工具索引

[上游的英文指南](vendor/pstack/docs/guide/README.md)介绍了 pstack 的基础用法。下表按任务列出 Codex 版的操作入口。

| 我想做什么 | 从这里开始 | 能看到什么 |
| --- | --- | --- |
| 动手前找旧入口和重叠功能 | [产品检查](docs/product-review.md) | 从界面词定位旧行为，记录要保留的操作和维护者意见 |
| 把验收跟到最终提交 | [版本验收](docs/acceptance.md) | 两版实测、上游冲突、过期证据和合并后的文件核对 |
| 睡前选任务，醒后试改动 | [对话清单](docs/delivery.md#开发前后各试一次) | 回复编号选任务，亲测后再决定哪些可以提 PR |
| 接手多服务项目 | [环境探测与启动](docs/lab-stack.md) | Python 和 Node 离线依赖、SQLite、测试登录和服务联调 |
| 试用两版 Electron 应用 | [桌面试用与探索](docs/app-trial.md) | 独立启动入口、相同操作下的截图、录屏和异常 |
| 向上游贡献 | [Fork 跟进](docs/lead-fork.md) | 查重、上游变化、试合并和跨轮评审意见 |
| 把需求拆给多个执行者 | [工程派工](docs/lead.md) · [功能开发](docs/feature.md) | 任务依赖、接续记录和待审补丁 |
| 调查用户报障 | [Benny](docs/benny.md) · [截图与回访](docs/feedback.md) | 修复前后的输出、对照用例和独立复核意见 |
| 比较多种实现 | [Arena](docs/arena.md) · [多候选评审](docs/arena.md#多候选工程评审) | 独立候选、匿名评分、补丁融合与复测 |
| 验收网页和服务 | [项目 QA](docs/project-qa.md) · [Sandcastle](docs/sandcastle.md) | 浏览器录屏、健康检查和本地回滚演练 |
| 跟进同仓 PR | [多轮 PR 跟进](docs/pr-campaign.md) | 对应到具体提交的 CI 失败、评审意见和返工记录 |
| 复查老问题 | [持续维护与工程记忆](docs/maintenance.md) · [常在线服务](docs/lead-service.md) | 相似报障线索和历史用例的复测结果 |

## 接入自己的项目

### 先让 Codex 修一次购物车

在 Codex 中打开本仓库。[AGENTS.md](AGENTS.md) 指向随仓技能和操作说明。这个例子特意保留了一个计算错误，需要 Node.js 和可用的进程隔离环境。把这段话发给 Codex。

> 用 Benny 调查购物车，指定 `--map examples/feedback/node/project.json`。商品单价 `$7`，输入 `12` 时总价只显示 `$7`，应该是 `$84`。先复现，再修复。输入 `4` 时仍应得到 `$28`。请让另一位执行者复核，再从原始提交重放。只在本地留下补丁和测试结果，不要推送。

复核通过后，查看案例目录里的 `candidate.patch`、`before.json`、`after.json` 和 `review.json`。原仓库的代码保持不变。[Benny 操作说明](docs/benny.md)解释了无法复现、已有修复或有人认领时会怎样处理。

### 换成你的仓库

1. 按[配置说明](codex-setup.md)选择插件，或让 Codex 读取本仓的 [Codex 适配说明](vendor/pstack/docs/harness/codex.md) 和 [poteto-mode](vendor/pstack/skills/poteto-mode/SKILL.md)。
2. 指定目标仓库和提交，列出允许修改的文件、启动命令和测试入口。可参考[工程环境示例](docs/lab.md)和 [Benny 项目映射](docs/benny.md#换一个项目)。
3. 给出一个出错的输入，再给一个原本就正确、修完也应保持不变的输入。让 Codex 在临时副本里运行两组用例。

## 一次真实的桌面应用贡献

[Yorushika Player #23](https://github.com/Asuka-deer715/yorushika-player/pull/23) 把作品图录和原有故事时间线放在一个入口里。我们起初做了第二条时间线。和维护者讨论后，曲目之间的呼应留在歌旁，原来的访谈、手账和解锁进度都要保留。

这段经历促成了[产品检查和版本验收](docs/acceptance.md)。合并后，我们用新工具回放了原版和最终提交。输入「故事时间线」能找到旧入口及相邻的访谈和解锁代码。原版的 9 项、候选的 55 项定向离线测试通过，合并后的文件树与候选一致。这次回放使用了播放器自己的测试，没有重新登录流媒体平台。

更早的 [#19](https://github.com/Asuka-deer715/yorushika-player/pull/19) 已关闭。用合成素材重放时，另一位歌手的同名视频从候选中消失了，两版仍有相同的资源加载错误。现在桌面报告会把这两件事分开写。

## 使用边界

- **离线示例**中的两次 `PASS` 分别表示随仓 pstack 源码与固定版本一致，以及六个 CSV 用例符合预期。示例运行两份已有实现，不调用模型，也不测试浏览器。
- **完整环境检查**还需要支持 Zstd 的 Node.js、Bun 和 `watch-pr` 依赖。网页验收需要 Playwright、Chromium 和录屏组件。部分隔离测试依赖 macOS 的 `sandbox-exec` 或 Linux 的 Bubblewrap。见[环境检查与交付](docs/delivery.md)。
- **数据与费用**由你控制。先审查陌生项目和命令，把私有日志、密钥和截图留在仓库外。[Arena](docs/arena.md) 默认用 DeepSeek 担任候选 B 和裁判。调用前先确认可外发的内容和预算。
- **外部操作**需要分别授权，包括公开评论、推送、合并和发版。关机后继续工作需要另一台在线主机或云环境。[交接实验](experiments/offline-handoff.md)记录了已验证的范围。

## 深入了解

- [pstack 的工程实践](workflow.md) · [早期访谈](history-and-decisions.md) · [方法对照](author-experiments.md)
- [用两个临时提交重放购物车修复](docs/cloud-replay.md) · [参与社区讨论](docs/delivery.md#了解目标社区的交流习惯) · [贡献指南](CONTRIBUTING.md)

## 来源与许可

本仓原创代码和文档采用 [MIT](LICENSE)。`vendor/pstack` 来自 [alainkaiser/plugins 的固定提交](https://github.com/alainkaiser/plugins/tree/c337366373ce1744070e307b72701c87dfe8317b/harness/pstack/codex)，保留 [Lauren Tan 的 MIT 许可证](vendor/pstack/LICENSE)。页首插画取自 [pstack 官方指南](https://github.com/cursor/plugins/blob/main/pstack/docs/guide/02-poteto-mode.md)。
