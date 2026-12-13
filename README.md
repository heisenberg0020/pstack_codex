# pstack_codex

让 Codex 复现一个问题、写出修复，再用同一份输入证明它修好了。你可以在提交 PR 前拿到补丁、失败样例和一份能在新目录里重跑的验证记录。

[快速开始](#快速开始) · [接入自己的项目](#接入自己的项目) · [工具索引](#工具索引) · [贡献指南](CONTRIBUTING.md) · [MIT](LICENSE)

这是一个独立维护的社区项目。它把 Lauren Tan（[@poteto](https://github.com/poteto)）的 [pstack](https://github.com/cursor/plugins/tree/main/pstack) 工程方法带到 Codex，在随仓的 [Codex 适配版 0.15.51](vendor/pstack/) 上增加了故障复现、独立复核、浏览器验收和 PR 跟进工具。

## 快速开始

先试一个会让整批导出中断的小问题。任务 E 第 3 次执行被上报了两次，一条成功，一条失败。旧版遇到冲突就退出，新版保留其余六项，只把 E 标成 `needs_review`。

在 macOS 或 Linux 上准备 Git 和 Python 3.12 或更高版本。如果你的 Python 3.12+ 命令是 `python3`，请相应替换下文的 `python3.12`。克隆后这组命令可离线运行，无需 Codex 账号、API 密钥或第三方 Python 包。

```sh
git clone https://github.com/heisenberg0020/pstack_codex.git
cd pstack_codex

python3.12 -IB tools/doctor.py --source-only
work=$(mktemp -d)
python3.12 -IB tools/verify.py --out "$work/proof"
cat "$work/proof/v2-conflict.stdout"
```

两次检查都应显示 `PASS`。打开结果，留意第 5 条任务。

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

把下面两行接着粘贴到同一个终端。第二次运行只读取刚生成的证据包。两份报告一致时，`cmp` 不输出内容，退出码为 0。

```sh
python3.12 -IB "$work/proof/tools/verify.py" --out "$work/replay"
cmp "$work/proof/report.json" "$work/replay/report.json"
```

这段演示复测了[两份已有实现](experiments/prototype-feedback/)，包括打乱行序、重复上报和后续重试。想让 Codex 自己调查一个新问题，可以继续往下试。

## 接入自己的项目

在 Codex 中打开本仓库。项目入口 [AGENTS.md](AGENTS.md) 指向随仓技能和操作说明。先试着把这段话发给 Codex。

> 用 Benny 查一下 `examples/feedback/node` 里的购物车。一件 7 元，买 12 件只算了 7 元。请先复现，再修复。买 4 件仍然应该是 28 元。把补丁和复测结果留在本地，不要推送。

这个例子需要 Node.js 和可用的进程隔离环境。仓库里的购物车特意保留了错误，便于反复验证。详见 [Benny 的项目映射与复测](docs/benny.md)。

在其他仓库工作时，按[配置说明](codex-setup.md)选择插件，或让 Codex 读取本仓的 [Codex 适配说明](vendor/pstack/docs/harness/codex.md) 和 [poteto-mode](vendor/pstack/skills/poteto-mode/SKILL.md)。把目标项目的检出、允许编辑的文件和真实测试入口交给它。[工程环境示例](docs/lab.md)展示了怎样在临时副本里完成这一步。

## 工具索引

| 我想做什么 | 从这里开始 | 会得到什么 |
| --- | --- | --- |
| 把需求拆给多个执行者 | [工程派工](docs/lead.md) · [功能开发](docs/feature.md) | 有依赖顺序、能接续的任务和待审补丁 |
| 排查用户报障 | [Benny](docs/benny.md) · [截图与回访](docs/feedback.md) | 修改前后的同一组复现输入、对照结果与独立复核 |
| 比较两种实现 | [Arena](docs/arena.md) | 独立候选、匿名评审和本地复测结果 |
| 验收网页和服务 | [项目 QA](docs/project-qa.md) · [Sandcastle](docs/sandcastle.md) | 浏览器操作、录屏、健康检查和本地回滚演练 |
| 跟进 CI 和评审 | [多轮 PR 跟进](docs/pr-campaign.md) | 绑定提交的失败证据、返工记录与复测 |
| 复查老问题 | [维护与工程记忆](docs/maintenance.md) · [常在线服务](docs/lead-service.md) | 重复故障线索、回归结果和跨任务复测建议 |

不同工具有各自的运行条件。完整环境检查还需要 Node.js 和 Bun。网页验收需要 Playwright、Chromium 和录屏组件。部分隔离测试依赖 macOS 的 `sandbox-exec` 或 Linux 的 Bubblewrap。见[环境检查与交付](docs/delivery.md)。

## 一次真实的桌面应用贡献

在 [Yorushika Player 的影像选择 PR](https://github.com/Asuka-deer715/yorushika-player/pull/19) 中，旧版把另一位歌手的同名视频也列了进来。用相同的四段合成视频在 macOS 上操作 Electron，新版只列出对应歌手的三个版本。切换两场 Live、收藏、关闭预览后，原来的播放进度和队列都保留了。

这次使用了项目专用的桌面测试脚本。该提交的 295 项本地测试通过，未覆盖 Windows、Linux 和真实平台账号。写 PR 前还参考了[维护者对旧用户体验的反馈](https://github.com/Asuka-deer715/yorushika-player/pull/11#issuecomment-7648693249)，把“只有一个视频时还要不要多点一次”留给作者判断。[社区交流约定](docs/delivery.md#了解目标社区的交流习惯)

## 使用边界

- 先检查项目和命令再执行。用专用副本运行陌生代码，证据目录放在代码仓库外，避免把日志、截图和私有数据提交到 Git。
- Arena 可以接入 DeepSeek。启用前确认可外发的文件和调用预算，密钥只放在本机。[模型配置与费用边界](docs/arena.md)
- 发布评论、推送分支、合并和发版分别需要授权。要在本机关机后继续工作，需要另一个在线执行环境。[云端交接记录](experiments/offline-handoff.md)

## 来源与许可

[工作方式与原始出处](workflow.md)记录了公开的工程实践。[早期访谈](history-and-decisions.md)和[方法对照](author-experiments.md)解释了这些做法的来历。

本仓原创代码和文档采用 [MIT](LICENSE)。`vendor/pstack` 来自 [alainkaiser/plugins 的固定提交](https://github.com/alainkaiser/plugins/tree/c337366373ce1744070e307b72701c87dfe8317b/harness/pstack/codex)，保留 [Lauren Tan 的 MIT 许可证](vendor/pstack/LICENSE)。
