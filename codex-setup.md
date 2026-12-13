# 在 Codex 配置和使用 pstack

安装和运行入口于 2026-12-13 更新。想先学 Lauren 的做法，可以从一个真实问题开始：给 Codex 一份原始输入，让它把第一份能判方向的实物带回同一条聊天。能持续跟进跨任务反馈、离线后继续派工，是在此基础上可以单独验证的能力。[Lauren 的功能开发演示，22:56 起](https://www.youtube.com/watch?v=y1-9yeYLJUo&t=1376s)

## 选择入口

| 需要的行为 | 工作在哪发生 | 怎样回来查看 |
| --- | --- | --- |
| 用本地文件调查、做原型、修复和核验 | 打开工作仓库的 Codex 项目，在同一主聊天下达目标。并发写代码时给执行者互不干扰的工作树或输出位置。 | 在原聊天看证据并纠偏。本机子 agent 共享文件系统。 |
| 一项工作在笔记本休眠期间继续 | 在桌面或 Web 选择 **Work in → Cloud**，选能访问目标仓库的环境。在该环境准备相同版本的代码、pstack、依赖和可执行的验证入口。 | 打开同一 Cloud 任务看产物、补意见。每项云任务有自己的工作区。 |
| 一位负责人能在两次交谈之间跟进，在第一项云任务结束后再派第二项 | 账号有 Dots 时，在 ChatGPT 打开一个个人 dot，指明已配置的 Codex Cloud 环境，并把跨任务跟进交给它。 | 让 dot 在你指定的对话带回结果。在它的 **Activity** 打开实际派出的任务。若派到本机，还需要电脑在线、应用开启。 |

dot 充当类似 Grok Bot 的反馈入口；工程步骤仍由 Codex 完成。其可用性受账号和工作区影响。端到端的自动接续应在自己的环境实测。[Codex Cloud](https://learn.chatgpt.com/docs/environments/cloud-environments) · [dot 如何管理任务](https://learn.chatgpt.com/docs/dots/tasks-and-memory) · [dot 账户资格](https://learn.chatgpt.com/docs/dots#access)

## 安装并确认实际使用的版本

已经在本仓开发时，可直接按[运行与交付说明](docs/delivery.md)检查源码、依赖、模型并行和证据包。新版本带有 `reframe`、`no-prose`、更新的 Eval 手册与 Lean 4 支持。旧实验保留其原始版本。

Lauren 的公开 pstack 在 `cursor/plugins`。本仓库以该项目的 **0.15.48** 快照研究原版行为。下面的 Codex 安装使用 **alainkaiser 的 0.15.51 社区适配**，固定到提交 `c337366373ce1744070e307b72701c87dfe8317b`。两者的模型和技能调用约定应查阅对应版本。[原版快照](https://github.com/cursor/plugins/tree/b7b93c36be9bcc36a74db438e0fd385d660bc559/pstack) · [Codex 适配 PR](https://github.com/cursor/plugins/pull/1143) · [固定版适配说明](https://github.com/alainkaiser/plugins/blob/c337366373ce1744070e307b72701c87dfe8317b/harness/pstack/codex/docs/harness/codex.md)

先查看当前 CLI 提供的插件命令及已有市场。

```sh
codex --version
codex plugin --help
codex plugin marketplace list --json
```

全新环境可按下面的方式添加。若已经配置名为 `cursor-plugins` 的市场，先核对其来源。来源与固定提交相符可跳过第一条；若指向其他仓库，应先保留该环境现有插件，再用独立 Codex 配置试用这个适配。

```sh
codex plugin marketplace add alainkaiser/plugins \
  --ref c337366373ce1744070e307b72701c87dfe8317b \
  --sparse harness/pstack/codex --sparse .agents/plugins --sparse origin-apps
codex plugin add pstack@cursor-plugins --json
codex plugin list --marketplace cursor-plugins --json
```

1. 核对列表中的版本、来源、`installed` 和 `enabled`。若项目已有自己固定的 pstack，优先沿用其版本，并从技能选择器确认选到的项目路径。
2. 在支持技能选择的 Codex 输入框选择 **pstack → setup-pstack**，或输入 `$pstack:setup-pstack`。模型只选当前宿主能调用的。起步可让执行者继承主模型，再根据任务指定复核者。两个同模型的新上下文可以独立核证；要研究跨模型家族评审，还须有第二个可调用的模型家族。
3. 在新任务中显式选择 **pstack → poteto-mode**，或输入 `$pstack:poteto-mode`。若项目已有约定由协调者启用，使用者平时直接说需求即可。在研究“客户端是否真的加载插件”时，查看本轮技能选择和执行记录。助手也能直接阅读对应版本的 `skills/poteto-mode/SKILL.md`、`docs/harness/codex.md` 和选定的 playbook；这种方式记为“按文件执行”。[适配版技能与调用说明](https://github.com/alainkaiser/plugins/blob/c337366373ce1744070e307b72701c87dfe8317b/harness/pstack/codex/docs/harness/codex.md)

## 让项目有一位负责交付的人

下面是可贴到项目主聊天的职责说明。反复采用后，可以放进项目已有的 `AGENTS.md`。

> 用本项目指定版本的 poteto-mode。收到任务时，先用自己的话复述原始问题，说明最早能给我看什么，然后按已有授权继续。新功能先给能比较的原型。已有缺陷用用户实际入口复现，修好后用同一输入重跑。调查要交回能核对的原文、数据或命令。
>
> 收到追加意见时，先确定它改变了哪个任务的目标或验收条件，再交给正在负责那件事的人。委派时附原始材料、版本、新约束和预期交付物。第一份能帮我判断方向的结果回到这里。可解决的失败继续处理，确实需要我取舍时，带证据和建议来找我。已验证的改动集中待审，由我决定合并。
>
> 起草或修改 Issue、PR、评论和评审回复之前，先读目标仓的贡献要求、模板、当前讨论和近期同类贡献中维护者的回复。在本地记下哪条反馈影响了写法，交接时一起传给执行者。保留必填内容，语言、结构和详略跟随目标社区，覆盖 pstack 默认的英文分节。样本不足时简洁中性地写。只在已有授权内发送，保留指定的草稿状态。

第一次试用可以挑一个你知道怎样判对错的例子，例如“导出过程成功，但保存的 CSV 少了最后一行”。给一份能触发问题的文件和普通用户会用的导出入口。要求交付修改前后的**实际导出文件**，检查行数、最后一条记录和修改版本。若原工具对某些输入本来就应过滤行，先用输入说明和过滤条件确定预期行数。这个反馈足够具体，能让协调者在改代码前就发现自己是否理解错了。

对长任务，协调者保留目标与证据。一个实现者可持续负责一项改动，独立核验者用新上下文重走实际入口。当天希望集中审合并项时可指定 pstack 的 **Autopilot-stack**。它把当前提交已验且 CI 通过的 PR 交给人决定合并。回来时可用 `$pstack:ketchup` 看产物、变化和待决项。重复失败先找共同原因，把能稳定判错的条件写入接口、测试或持续集成，然后用同一个旧输入确认这次确实会拦住错误。[Engineering Lead 原模板](https://x.ai/bot/marketplace/bots/engineering-lead) · [上游隔夜交付指南](https://github.com/cursor/plugins/blob/b7b93c36be9bcc36a74db438e0fd385d660bc559/pstack/docs/guide/07-overnight.md)

## 有两种反馈可以直接这样发

- **描述有歧义。** 「用户说导出少了一行。请先分清有哪些可能；给我一个能把它们区分开的观察，再决定查哪一层。」若已经知道接口有该行而落盘文件没有，直接给这两份证据，要求从两端之间找第一次丢失的位置。当前适配已包含 [reframe](vendor/pstack/skills/reframe/SKILL.md)，可在 Codex 选择 `$pstack:reframe`。[两道题的实际对照](experiments/reframe-comparison.md)
- **看到首版后改要求。** 「请把这条意见带回刚才那张任务卡。保留第一版，用刚才失败的输入演示新版，再跑一次原本正确的样例。把两份输出带回这里。」需要延续未提交草稿时可附路径和哈希。在这次实测里，dot 自己从原卡取到了两者。[同一任务的两版实物](experiments/prototype-feedback/README.md)

## 可选的 dot 和 Cloud 交接

在 Codex Cloud 先选定或创建目标环境，确认能检出目标版本，能读取正确版本的 pstack，也能运行同一个验证入口。把仓库、环境名称和结果应返回的对话告诉 dot。下面这段可在 dot 的聊天中作为持续职责保存。[创建 dot](https://learn.chatgpt.com/docs/dots/getting-started) · [给 dot 持续指令](https://learn.chatgpt.com/docs/dots/controls#set-custom-instructions)

> 这里是我交代「项目名称」工作和收结果的地方。同一问题的反馈补到原任务。需要云端执行时，用「环境名称」为目标仓库创建任务，给出原始链接、版本、验收和授权范围。跟进你派出的任务，带回实际产物。需要独立复核时，首项完成后让另一项云任务核对同一份产物。把两个任务链接、分歧和需要我决定的事带回这里。

若要从 Slack 接反馈，先试一次点名委派。团队使用 `@ChatGPT` 需要管理员配置 Cloud 委派与已发布、已共享的环境。持续监听需另行指定受支持的频道、事件、筛选条件及回报位置，让负责人确认实际建立的触发。可按原帖链接归并重复报告，并把新的复现输入送给原任务。[Slack 委派说明](https://learn.chatgpt.com/docs/third-party/slack) · [dot 的事件监听](https://learn.chatgpt.com/docs/dots/tasks-and-memory#event-monitoring)

**离线接续如何验收。** 选择允许上云的只读样例。确认首个任务已开始、复核任务尚未创建，再让本机离线。用另一台设备在原对话补充复核条件。观察首任务结束后是否创建了第二个独立任务，第二项有没有收到修订后的要求，最终证据是否回到指定对话。保留两条任务链接、时间与实物；遇到需要人搬运信息的步骤，就记录实际阻塞位置。单个云任务运行至完成和跨任务接续可以据此分别报告。
