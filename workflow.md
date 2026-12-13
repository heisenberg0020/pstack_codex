# Lauren Tan 怎样把工作交给 agent

Lauren Tan（@poteto）把来自用户和同事的新信息交给 Grok Bot，再让 Cursor 里的执行者返回可操作的原型、复现录像或性能测量。这个分工给人留下两个关键动作：判断眼下什么值得做，以及看到第一版后改变方向。初次阅读可以先看[真实功能案例](#feature)、[缺陷和迁移案例](#verification)与[她怎样交接过夜工作](#overnight)。

截至 2026-11-28。文中的个人做法引自 Lauren 的演示或署名文章，涉及团队产量的数字按其自述记录。插件命令和默认值以 pstack **0.15.48**、提交 `b7b93c36be9b` 为准。文末的复刻练习是依据这些材料设计的实验建议。Lauren 未公开的内部驱动、权限、成本和日程，在公开证据之外。[pstack 固定源码](https://github.com/cursor/plugins/tree/b7b93c36be9bcc36a74db438e0fd385d660bc559/pstack) · [Lauren 讲内外循环，35:08](https://www.youtube.com/watch?v=MN9dGgmLyso&t=2108s)

<a id="feature"></a>

## 跟着 Lauren 做完一个功能

在 YC 访谈里，她展示了一次从想法到交付的真实合作。开头只有一段她在 X 上看到的视频。她把链接贴进团队 Slack 讨论串，问自己的工程 bot，要让 Grok Bot 支持视频里那样的体验，需要做什么。这时她已经能指认想要的效果，还没有规定实现办法。[Lauren 展示原讨论，22:56](https://www.youtube.com/watch?v=y1-9yeYLJUo&t=1376s)

Bot 派了一个 Cursor Cloud Agent。它在自己的虚拟机启动真正的 Grok Bot 客户端，做出原型，把截图和录像放回那条 Slack 讨论串。Lauren、同事 Samantha 和另一位产品经理都能看着同一个交互指出哪里合适、哪里要改。她回忆整个讨论约 200 条消息，自己在这个项目中没有打开 Cursor，也没有逐行读这份 PR。她亲自判断的是正在成形的产品体验。她把能够这样交付归因于此前在代码结构、静态检查和运行工具上的投入。具体 PR、内部对话与原型没有一并公开。[演示和解释，24:46–27:29](https://www.youtube.com/watch?v=y1-9yeYLJUo&t=1486s)

**从案例推断**，她省去的环节包括自己启动应用、替 agent 取证、把结果转给产品同事，再把他们的反馈翻译回工程任务。人的意见在原型还容易改的时候就能进入下一轮。在同一访谈的另一个例子里，她先让自己的 bot 找 Data Bot 查有多少人受影响，用数据判断事情值不值得做。这是排优的例子，与上面的视频原型是两件事。[排优示例，19:31](https://www.youtube.com/watch?v=y1-9yeYLJUo&t=1171s)

维护工作的交接方式又不同。她发布版本时会先通知 Slack 里的发布 bot **Sandcastle**。它把本次涉及的 PR 发给贡献者征询阻塞事项，跟构建，再派执行者在真实应用上验证，有人按功能地图检查，有人自由探索。发现高优先级问题后，由工程 bot 建 Project 负责分诊与修复。贡献者提出异议时，Sandcastle 暂停并通知 Lauren。她可以按严重性决定哪些修复进入本次补丁、哪些随下一版发布。这一例中，发布协调、工程执行和版本取舍各有负责人。[Lauren 的发布与 QA 原帖](https://x.com/poteto/status/2107527180263829827) · [她对暂停发布的说明](https://x.com/poteto/status/2107538297509777871)

**一个功能做好以后，谁决定要不要发？** 在同场 YC 访谈里，Roman Ugarte 给出团队的两个实例。按他的说法，Lauren 搭的 Sandy 从产品、支持渠道和 X 收集反馈，部分小 bug 可以自动复现、修复和合并。动到用户每天都看的按钮和交互时，团队会先自己用上一段时间；即使 PR 已经写好，内部体验反馈好坏参半，默认也暂缓发布。Lauren 接着解释，她想把维护节省的时间留给这样的体验判断。内部试用的具体门槛是 Roman 对团队做法的描述。这里只能确认 Sandy 在这个案例里的职责，其与 Sandcastle 是否为同一个 bot 尚待核实。[Roman 讲两个案例，53:46](https://www.youtube.com/watch?v=y1-9yeYLJUo&t=3226s) · [Lauren 回应，55:05](https://www.youtube.com/watch?v=y1-9yeYLJUo&t=3305s)

## Grok Bot、Cursor Projects 与 Cloud Agents 怎么配合

Lauren 用两个相连的工作环节，把新信息及时交给正在解决对应问题的 agent。她把 **Grok Bot 用于外循环**，从 Slack、X、邮件、Linear 和会议取回反馈与新约束。**Cursor Projects 负责内循环**，按一项工作持续积累上下文，由 coordinator 拆分、调度、追踪。**Cloud Agents 执行具体任务**，各自在独立机器上准备环境、修改、运行应用、验证和回报。方向和证据变化时，Lauren 可以沿原线程继续调整。她也使用轻量的单次 Cloud Agent，以及持续多项任务的 Project。 [本人 LinkedIn 工作配置](https://www.linkedin.com/posts/laurenelizabethtan_cloud-agents-and-cursor-harness-improvements-activity-7495972438262853632-bLQ5) · [Matt Pocock 访谈 35:08–45:28](https://www.youtube.com/watch?v=MN9dGgmLyso&t=2108s) · [pstack 指南第一篇全文](https://threadnavigator.com/thread/2094457600259842065/)

上述流程来自她对典型交接的描述。任务可以在 Slack 直接触发，也可以由 Grok Bot 相互传递上下文后再派工。Cursor 官方还说明，Projects 同步研究、产物和测试做法，并能在需要时派本地 agent 运行机器相关的测试。项目也能自己订阅 Slack、定时执行或追踪 PR。 [本人访谈 40:49](https://www.youtube.com/watch?v=MN9dGgmLyso&t=2449s) · [Cursor Projects 发布说明](https://cursor.com/blog/projects#direct-thousands-of-agents-through-one-coordinator)

下面的交接图是对访谈和模板的归纳。一次性请求可以直接派给一个执行者。产品原型往往在开 PR 之前就回到讨论里，后续意见还会改变验收条件。

```mermaid
flowchart LR
    person["Lauren 与同事"] --> intake["Grok Bot<br/>归集原帖、客户反馈和新约束"]
    intake --> project["Cursor Project<br/>保留意图、协调分工"]
    project --> worker["Cloud Agent<br/>调查、实现、跑真实应用"]
    intake -->|单次任务| worker
    worker --> sample["运行结果、原型或失败证据"]
    sample --> person
    person -->|纠正方向| project
    sample -->|证据满足本次条件| review["提交、待审或按授权合并"]
    review -->|重复故障| fix["改架构、接口、检查或测试"]
    fix --> worker
```

### 她实际怎样分工

| 公开角色 | 任务和实际例子 |
|---|---|
| **Chief of Staff** | 大型任务往往从这里开始。可能先在 Notion 规划，随后由 Chief of Staff 理出阶段并把工程部分交给负责人。她也把各类临时杂事交给这一入口。 |
| **Matcha，工程负责人** | 她让 Dr Eggbot 把拆小任务、明确下属 bot、委派和监督写进职责。几个工程 bot 继续派 Cloud Agents，选择适合任务的模型与推理强度。从 Grok Bot 发起后，可以在 Cursor 或浏览器检查执行。 |
| **Potato，X 反馈收集** | 9 月演示时她说大约每 30 分钟查看 X 提及，汇总多名用户提到的同一问题。她可以直接让 Matcha 去找 Potato 了解原材料，再向她提交设计建议，免去人工搬运多条帖子。她也提到部分社交 bot 连了 LinkedIn，自己更常用 X。 |
| **Dr Eggbot，bot 设计与维护** | 先问少量偏好，再创建聚焦于一个职责的 bot。她会让它给 bot 取食物主题名字。它还能查看 bot 与过去对话，建议新增 skill、分拆职责或调整例行任务，并查找频繁唤醒带来的成本。公开模板要求使用工作所需的工具，写清明确排除的职责，给编码 bot 加验证要求。 |
| **Tsuki，个人助理** | 她在演示中把会议详情的 Slack 链接交给 Tsuki。助理把时间、舱位和地点限制变成可比较的出行方案，预订前请她批准。这是既能交付方案、又保留购买决定的例子。 |
| **Crumb，本机整理示例** | 她演示 Grok Bot 的远端电脑与本地执行能力如何配合。获她授权后，bot 可以操作 Mac 上的 Linux 虚拟机。她也用 Crumb 查找占用本机磁盘空间的文件。 |

这些角色来自 9 月 27 日演示，名单随任务变化。11 月一次公开问答里，她自估当时约有 12 个，并说单个主要 bot 已经能做很多事。10 月 31 日的本人指南同样推荐少量好维护的角色。公开材料没有提供每个职能的现行私有提示词、完整权限表和例行任务。 [Peter Yang 本人演示 14:10、17:53、21:18、25:12、32:34](https://www.youtube.com/watch?v=xZ5TEaleUdg&t=850s) · [主持人的文字稿](https://raw.githubusercontent.com/petergyang/behind-the-craft-transcripts/main/transcripts/2026/174-we-built-grok-bot-here-are-our-14-best-bots-peng-zheng-lauren-tan.md) · [11 月问答录像](https://www.youtube.com/watch?v=doLKqG8TefU) · [10 月 31 日本人贴文](https://x.com/poteto/status/2116576229319233596)

### 交接、完成和升级的具体做法

1. **先把相关信号归成一个问题。** 她举例，一批看似各异的性能报告可能共享同一成因，派一个 agent 修每条会丢掉它们之间的联系。她还有一个 routine 专门观察 React 坏模式，只把发现写进一个文档。她隔几天看一次，决定是否存在值得系统处理的共同问题。 [Matt Pocock 访谈 43:34–48:52](https://www.youtube.com/watch?v=MN9dGgmLyso&t=2614s)
2. **发起 Cloud Agent 时，目标和验收证据一起下达。** 新功能要求跑真实应用并给视频、截图。性能工作先采 baseline trace，定位并做针对性修改，再让独立 worker 重测。由 Bot 派工能保持协调者可用，也能把执行环境、上下文和模型选择交由实际 worker。不同机器有各自的依赖、运行与界面状态，且可复用初次配置后的环境快照。 [pstack 指南第一篇](https://threadnavigator.com/thread/2094457600259842065/) · [11 月问答“Cursor Cloud Agents vs Grok Bot”](https://www.youtube.com/watch?v=doLKqG8TefU)
3. **跟到问题结案。** Lauren 发布的 Engineering Lead 模板，优先追问已有 Cloud Agent 或 Project，保留上下文。按工作日节奏跟 CI、评审和久未推进的任务。完成条件是 PR 已合并、任务明确放弃，或交还给人。只有人能解除的阻塞、PR 已就绪或事项完成时通知，其他状态汇总进摘要。该规则属于公开模板。 [Engineering Lead 官方模板](https://x.ai/bot/marketplace/bots/engineering-lead)
4. **放行方式随工作而变。** Benny 的早期做法产出草稿。11 月她在 AI Engineer 介绍已成熟的 Grok Bot 发布循环，切 release 自动启动 Project 运行新 build，让 agent 实际点击应用找回归，修复后走团队自动验证和合并。同一时期的 YC 节目还讲到，她曾用一个 Slack 线程带 bot 做完一整个功能，期间本人没打开 Cursor。 [AI Engineer 演讲 15:11](https://www.youtube.com/watch?v=O_zcc6Xl12g&t=911s) · [YC 主办方节目](https://www.youtube.com/watch?v=y1-9yeYLJUo) · [YC 原始公告](https://x.com/ycombinator/status/2121632207303582049)

### 建 bot、接数据和设触发器

- **先定义一个可交付结果。** 她推荐把 bot 当新同事带。口述目标、自己平时怎么做、判断依据、使用工具、信息从哪来、怎样检查和收到反馈，让它用自己的话复述，纠正后再执行。示例选真实曾经失败过的情况，例如两个系统里的预约时间冲突该信哪个、等待信息怎样继续且不产生重复预约。 [10 月 31 日本人指南](https://x.com/poteto/status/2116576229319233596) · [《Automate Anything with Grok Bot》本人全文](https://pstack.ganhai.cloud/en/from-poteto/automate-anything-with-grok-bot-zh/) · [11 月问答录像](https://www.youtube.com/watch?v=doLKqG8TefU)
- **给反馈来源、确定性脚本与可更新的 skill。** 让 bot 找到结果，才能了解下一次怎样改。她用小生意客户评论、访问记录和稳定 ID 举例，演示如何关联投诉与服务环节。可机械重现的步骤交给脚本，判断规则或需要贯穿长对话的任务说明写成 skill，可以放在独立私有 Git 仓库随版本维护。一个接入现有 API 的公开范例是 tinkabot，将 API 包成 MCP + skills，先厘清数据形状、做够用的骨架并本地验证，发布时等待 owner 授权。 [《Automate Anything with Grok Bot》](https://pstack.ganhai.cloud/en/from-poteto/automate-anything-with-grok-bot-zh/) · [tinkabot 官方模板](https://x.ai/bot/marketplace/bots/tinkabot)
- **定时、事件与手动入口各有用途。** 低频观察用摘要，明确事件用过滤后的订阅或 webhook，临时任务直接在 Slack @ 工程 Bot。她在 10 月 31 日的通用成本建议是定时通常最多每小时一次，过滤订阅事件，减少空唤醒。9 月约半小时的 Potato 配置是她自己当时举的实例。10 月 27 日发布的 tibot 默认每天给一次有排序的摘要，可自行设成每小时。该模板搜提及与关键词，过滤噪声、翻译外语帖子，可选屏蔽攻击性账号。11 月她还建议按 bot 看用量、找出冷门 routine、合并或降低频率。 [10 月 31 日本人指南及回帖](https://x.com/poteto/status/2116576229319233596) · [tibot 本人贴文](https://x.com/poteto/status/2115205951649423585) · [tibot 官方分享页](https://x.ai/bot/xZ4wRvomWqzCXnyYFr7i3) · [11 月问答](https://www.youtube.com/watch?v=doLKqG8TefU)
- **公开模板怎么落到实际配置。** Engineering Lead 首跑向使用者确认仓库、任务跟踪工具、评审习惯、bot 身份和摘要频道。其五项公开 skill 涵盖首跑、拆任务、追 agent 和 PR、以 bot 身份开 PR 并注明提出请求的人为共同作者、写摘要。该模板没有公示精确的工作日时刻。Dr Eggbot v2 公布了两项定时例程，工作日 08:44 扫描对话里反复出现的阻碍，周一 08:49 检查其他 bot 的例行任务是否浪费 token。模板说明以太平洋时间表述这两个时刻，例程页面写本地时间，照着看时应以实例时区为准。两个例程都在无事可提时保持安静，有建议时等人选定才创建。首次导入先配置 pstack，确认例程已实际生成，只有存在实际仓库且尚无验证 skill 时才生成验证入口。 [Engineering Lead 官方模板](https://x.ai/bot/marketplace/bots/engineering-lead) · [Dr Eggbot v2 官方模板](https://x.ai/bot/marketplace/bots/dr-eggbot-v2)
- **会议可以直接带来待办与验证。** 她在 11 月问答中举的具体委派方式，是让 bot 参会和记决议，识别分给她的 action items，开 Project 处理，再回来用视频展示完成情况。YC 对谈强调逐步建立信任后再扩权。她的 Tsuki 下单实例保留人类批准。公开产品文档将 Slack 集成与 Slack routine 触发分作不同设置，并说明连接器、Vault、审批和 Team Bots 的共享行为。 [参会用法本人帖文](https://x.com/poteto/status/2121323671587606654) · [11 月问答](https://www.youtube.com/watch?v=doLKqG8TefU) · [YC 对谈 14:46、18:37](https://www.youtube.com/watch?v=y1-9yeYLJUo&t=886s) · [Grok Bot Skills and routines](https://docs.x.ai/grok-bot/skills-routines-and-automations) · [Grok Bot 权限和隐私设置](https://docs.x.ai/grok-bot/approvals-security-and-privacy) · [Team Bots 文档](https://docs.x.ai/grok-bot/team-bots)

**她举过一条带时间条件的反馈流程。** 监听产品反馈频道 → 开 Linear 工单 → 派 Cursor Cloud Agent 用 pstack 分诊和复现 → 明确复现后做修复并让一小组 agents 实际检验 PR → 如果检验通过，在 Slack 通知她，此例设定在一小时内允许她要求变更，否则按配置重整提交并自动合并。发布门禁和其他高风险工作有自己的条件。 [Lauren 的日常反馈流程原帖](https://x.com/poteto/status/2107510472601985336)

## Lauren 怎么理解问题，再动手

她在《The Complete Guide to pstack Pt. 2》公开了自己的做法。她会先决定要解决什么、哪些事实需要弄清楚，再用原型和实际结果减少设计里的猜测。遇到她能判断的目标、架构取舍与产品体验，她会亲自看证据、作决定。 [Lauren 原文（可读镜像）](https://threadnavigator.com/thread/2097732320606507506/) · [YC 访谈 52:20 起](https://www.youtube.com/watch?v=y1-9yeYLJUo&t=3140s)

1. **先让 agent 用自己的话复述问题。** 她遇到一长串 Slack 反馈时，会先把原帖交给 agent，让它用平实语言说清用户碰到了什么、她希望改变什么。她会把自己的根因猜测留到复述之后，以免搜索被过早引向某个解释。复述有偏差，一条消息就可以纠正。她自称最常用的提示就是请 agent 用自己的话复述她的目标。 [pstack 指南第二篇](https://threadnavigator.com/thread/2097732320606507506/) · [Lauren 的写作帖与回覆](https://x.com/poteto/status/2109885001584292091)
2. **把「现在怎么工作」与「当初为什么这样做」分别追到证据。** 4 月的独立版 `/how` 会把复杂调查分给 2–4 名探索者。11 月 15 日合入的改版取消了复杂度分档。本文固定的 pstack 版本中，显式调用 `/how` 时由一名只读执行者跟踪并解释运行路径；`poteto-mode` 走调查、功能、修复流程时则直接追代码。`/why` 先找引入设计及后来改动的 commit 和 PR 讨论，线索薄弱再向外查，并标明作者原话、自己的推断和记录中的空白。要向人解释现状与历史取舍时可用 `/teach`。[4 月独立版](https://github.com/poteto/how/blob/b1ef42969ea7a2bb50aa26c2480274828a0385e7/skills/how/SKILL.md#L22-L54) · [Lauren 的 11 月变更说明，第 4–5 节](https://github.com/cursor/plugins/pull/1236) · [固定版本的 `/how`](https://github.com/cursor/plugins/blob/b7b93c36be9bcc36a74db438e0fd385d660bc559/pstack/skills/how/SKILL.md#L9-L21)
3. **接着旧证据做，压缩历史给当前任务。** 做 Cursor 列表虚拟化时，同类故障跨许多次聊天，每开一条新聊天再交代一次很费时。她用 `/recall` 从过去的对话拉回最近相关情境，再读当前报错。对长任务她也用追加式日志记录决定、理由、证据与结果，完工时对照对话，并可用不同模型家族检查过程。稳定的操作方法需要反复运行时，她建议另存到版本控制里，让新会话可重新加载。 [pstack 指南第二篇](https://threadnavigator.com/thread/2097732320606507506/) · [Loops You Can Trust 原文镜像](https://threadnavigator.com/thread/2069824386283319343/) · [Matt Palmer 问答 17:49](https://www.youtube.com/watch?v=doLKqG8TefU&t=1069s)
4. **从使用者第一次怎么用倒推设计。** 她做 Dune 时先写一篇「如何用框架搭一个应用」的教程，让调用方如何接入、默认路径和接口形状先变具体。她把教程、操作指南、参考文档和原理解释视作四种阅读任务。对于目标已隐约清楚、却难以描述的工作，她 11 月分享的 `/reframe` 会从原始材料出发，给出专业术语、相邻领域的做法及类比失效之处。`/sharpen` 则提出该看的原始材料、合适的方法、独立验收依据，并改写提示。 [pstack 指南第二篇](https://threadnavigator.com/thread/2097732320606507506/) · [11 月 24 日本人帖](https://x.com/poteto/status/2125029185379008573) · [reframe](https://github.com/cursor/plugins/blob/b7b93c36be9bcc36a74db438e0fd385d660bc559/pstack/skills/reframe/SKILL.md) · [sharpen](https://github.com/cursor/plugins/blob/b7b93c36be9bcc36a74db438e0fd385d660bc559/pstack/skills/sharpen/SKILL.md)
5. **在同一个关键问题上做几个独立原型。** 界面交互会做两三个可丢弃版本，运行实际应用，比较截图、录屏或耗时。架构问题会让各方独立交付调用示例、核心类型和接口，再用另一模型按同一标准比较并综合。如果实际实现开始反复绕过接口、到处加状态，她愿意推翻原方案。她少做脱离运行证据的抽象方案对抗审查。选好设计后，才把大工作拆成小步骤，并给每一步留验证方式。 [pstack 指南第二篇](https://threadnavigator.com/thread/2097732320606507506/) · [How I Use Cursor 原文镜像](https://pstack.ganhai.cloud/en/from-poteto/how-i-use-cursor-zh/)

## pstack 如何把一个请求变成可交付工作

### 入口、工作环境与模型分工

`/poteto-mode` 是 Cursor 公开版入口，她在内部介绍时也称 `/lauren-mode`。收到请求的聊天持有任务、待办和委派责任。它先重述目标和最小满足条件，选择 playbook，把该路径的步骤放进待办，按步骤载入需要的技能。较大、跨系统、长时间无人值守或无法直接匹配的工作交给 `/figure-it-out` 做分段设计。Cursor 普通选择 slash 命令作用于该条消息，Mac 上 `Option+Enter`、Windows 上 `Alt+Enter` 可设为持续的自定义模式。她在公开指南里建议说清成果、完成条件和限制，把详细做法留给执行者。[路由指南](https://github.com/cursor/plugins/blob/b7b93c36be9bcc36a74db438e0fd385d660bc559/pstack/docs/guide/02-poteto-mode.md) · [入口源文件](https://github.com/cursor/plugins/blob/b7b93c36be9bcc36a74db438e0fd385d660bc559/pstack/skills/poteto-mode/SKILL.md)

- **提供五种输入。** 目标、能通过或失败的完成条件、你想看到的证据、已知线索、真实限制。例如“某版本导出少一行，复现后修。真实样本必须导出全部记录，交回前后行数和执行命令”。模糊缺陷先给原始报告，让 agent 独立复述，再给自己的原因猜测。[提示指南](https://github.com/cursor/plugins/blob/b7b93c36be9bcc36a74db438e0fd385d660bc559/pstack/docs/guide/02-poteto-mode.md)
- **把上下文放到适合的位置。** 工作简报以目标、具体任务、范围和验收开头，附源文件、工单或证据的指针。公开 `worker.md` 要求先读工作规则，按收到的验收范围执行。协调者掌握优先级、依赖与汇总，并审阅自己派出去的产出。修正、重试和后续项默认可交给新 worker，携带原任务、新约束、旧报告和分支。昂贵且无法重建的进程、工作树或未提交状态，才值得续接原执行者。[`worker.md`](https://github.com/cursor/plugins/blob/b7b93c36be9bcc36a74db438e0fd385d660bc559/pstack/skills/poteto-mode/worker.md) · [子 agent 规则](https://github.com/cursor/plugins/blob/b7b93c36be9bcc36a74db438e0fd385d660bc559/pstack/skills/poteto-mode/SKILL.md#subagents)
- **隔离并行任务的实际资源。** 同一环境的 worktree 只隔离代码。跑桌面应用时，还要关注端口、构建、应用数据、浏览器状态和测试账户。她早期在 Cursor 给每个 agent 做运行隔离，后来广泛使用各自有计算机的 Cloud Agents。跨多个 PR 的大工作，一个协调者看依赖，每个独立 PR 给一位明确的 owner。[《Loops You Can Trust》](https://threadnavigator.com/thread/2069824386283319343/) · [Cursor Projects](https://cursor.com/docs/agent/projects)
- **公开模型默认值按角色配置。** 快照里功能、重构、修 bug、性能、hillclimb、文字及判断默认走 Opus 5.5 `xhigh`，机械 worker 和默认运行验收走 Opus 5.5 `high`。多样性评审席位是 Fable 5.2 `high`、Opus 5.5 `high`、Gemini 4 Neon `xhigh`。Fable 在评审席位之外有例外条件，用户明确点名，或同一简报已两次由 Opus 5.5 `xhigh` 执行而未过验收。`/setup-pstack` 可按角色改模型、缩小评审组、调低推理预算，也可继承主聊天的模型。每多一个评审席位就多跑一个 agent。[固定版本的路由规则](https://github.com/cursor/plugins/blob/b7b93c36be9bcc36a74db438e0fd385d660bc559/pstack/skills/poteto-mode/SKILL.md#subagents) · [设置和成本](https://github.com/cursor/plugins/blob/b7b93c36be9bcc36a74db438e0fd385d660bc559/pstack/docs/guide/01-setup.md)
- **本人的选择会早于配置文件发生变化。** 她在 11 月下旬发帖说，自己当时在 Cursor 日常使用 Gemini Neon，又在回复中提到让 Opus 做评审。这个个人使用快照可以解释她那周怎样工作。要在另一个宿主复刻，请分别记录任务实际使用的模型和仓库自带的默认路由。[本人原帖](https://x.com/poteto/status/2125340394938593344) · [本人关于评审的回复](https://x.com/poteto/status/2125344778892292255)
- **个人模型选择会随阶段改变。** 她写过自己在一次 Cursor 面试项目里用 Opus 处理前端、用 Codex 处理系统部分。11 月 25 日（UTC+8）她发帖说，自己当时在 Cursor 日常使用 Gemini Neon。两处是她在特定时期的自述。公开 pstack 的委派模型仍可分别设置。[《How I Use Cursor》](https://pstack.ganhai.cloud/en/from-poteto/how-i-use-cursor-zh/) · [11 月自述原帖](https://x.com/poteto/status/2125340394938593344)
- **公开载体。** Cursor 中用 `/add-plugin pstack`，再用 `/setup-pstack` 配置。Grok Bot 有独立 marketplace 入口。Claude Code 有官方适配版本，命令带 `pstack:` 前缀，遇到 Cursor 专用的功能会按适配文档处理。这里记录的是她的工具箱，可从任务中单独借用一种做法。[公开 README](https://github.com/cursor/plugins/blob/b7b93c36be9bcc36a74db438e0fd385d660bc559/pstack/README.md) · [Grok Bot 插件](https://x.ai/bot/plugin/9717366)

### 公共版本有 22 条 playbook，按任务挑一条

| 路径 | 关键做法与交付 |
|---|---|
| Investigation | 只读梳理真实路径或历史。给出带文件或原始产物的判断，指出证据缺口。 |
| Bug fix | 同一界面复现，形成多个根因假设，用信号逐个排除。适合时先留下会失败的回归测试，再做最小改动并用原路径复验。 |
| Perf issue | 先做基线 trace，确认实际等待的那段路径，解释限制因素，再按同条件比较前后原始产物。 |
| Hillclimb | 先定目标指标、真实负载和基线，证明测量有辨别力后固定它。每轮只试一条有机制的假设，记录测量、判定与回退。停滞时换一类假设。 |
| Runtime forensics / Trace forensics | 前者从正在发生的卡顿、泄漏或空转采集信号。后者从已保存的 CPU profile、heap snapshot 或 trace 等证据找根因。 |
| Feature | 追真实调用路径，先定数据形状和 API。拆小范围实现，跑新行为，整理可逐步检查的提交。 |
| Refactoring | 先用特征测试、快照或等价比较固定旧行为，再分步改善结构，最后走真实入口证明行为等价。 |
| Prototype | 用可以丢弃的小实现解决设计分歧。保留能改变判断的观察，必要时重做正式实现。 |
| Visual parity | 固定基准画面、主题和状态，保存同条件截图，用图像对照验证迁移。 |
| Authoring a skill / Eval | 把可重复的任务写成可验的指引。用匿名样本、对照或可客观检查的行为验证修改是否真的改善结果。 |
| Opening a PR | 整理可审的提交和目标明确的 PR，附运行证据与影响范围。 |
| Babysit | 看冲突、审核意见、CI 与发布准备，继续修可证实的问题，停止于 merge-ready。 |
| Shipping | 新执行者逐个验 PR，在版本仍对应证据时从栈底向上交付，遇到第一项未获验证即停在该处。 |
| Autonomous run | 让单一任务在边界内持续，迭代检查可判定目标，每轮只做有依据的变更。 |
| Autopilot-full / Autopilot-stack | 前者在已授予合并权限的独立队列内运行到合并。后者交付已验 PR 供人合并，真实依赖才叠成 PR 栈。 |
| Session pickup / Pause safely | 从已有日志和实际分支恢复接手。暂停时完成或回退当前步骤、保存检查点和接续说明。 |
| Multi-phase plan | 将长任务拆成有验收和依赖关系的阶段，并让阶段末状态可检查。 |
| Worktree cleanup | 对已合并或已放弃的工作树做带状态核对的回收。 |

每个 playbook 有自己的适用条件和步骤，遇到特定任务时可直接回到源码。 [完整 playbook 目录](https://github.com/cursor/plugins/tree/b7b93c36be9bcc36a74db438e0fd385d660bc559/pstack/skills/poteto-mode/playbooks)

以 **Feature** 为例，公开流程在派人前看四件事。先做哪项会卡住其余工作？哪些路径可以独立交付？是否会共同写入同一状态？最小的安全拆分是什么？相互依赖的功能交一位 owner，推进到可以独立验收的阶段再分工。可独立交付的调查和实验适合并行。设计分歧可以用 `/arena` 让多路做同一简报再比较，已独立拆好的工作可以用 `/swarm` 一路一份范围和产物。[Feature 源文件](https://github.com/cursor/plugins/blob/b7b93c36be9bcc36a74db438e0fd385d660bc559/pstack/skills/poteto-mode/playbooks/feature.md) · [设计指南](https://github.com/cursor/plugins/blob/b7b93c36be9bcc36a74db438e0fd385d660bc559/pstack/docs/guide/04-design.md)

## 验收与交付怎么做

### 先让执行者能重走真实入口

| 改动 | 交付给审阅者的证据 |
|---|---|
| CLI | 跑真实子命令和代表性输入，给出命令、输出和退出状态。 |
| UI | 用运行中的应用走完操作。至少验证声称修改的流程，按需要检查取消、错误状态、重启或重新加载后的行为。 |
| 数据迁移或解析 | 用保存的真实或代表性输入重放，依据预期输出比较。 |
| 保存状态 | 写入后从实际来源读回，必要时重新启动后再查。 |
| 性能 | 固定版本、场景和负载，交替跑前后版本，报告中位数和范围，保留 trace 并说明限制因素。 |
| 多步并发状态 | 需要时建模或用生成输入查性质，给出反例、验证边界和运行产物。 |

`/benchmark-checklist` 的七个问题值得单独记。什么环节限制数字？双方跑的是生产对应配置吗？有没有超过物理上限？输出或错误是否一致？交替重跑能否复现？端到端用户等待是否改善？工作本身有没有发生在实际计时区间？缺任一关键信息时，指南允许返回 `inconclusive`。`/blast-radius` 用真实运行去确认一个小改动在其他调用路径上的关键影响。 [验收与交付指南](https://github.com/cursor/plugins/blob/b7b93c36be9bcc36a74db438e0fd385d660bc559/pstack/docs/guide/06-verify-and-ship.md)

### 把验收工具当成项目基础设施

1. **项目级功能地图。** 从用户能识别的功能名查到怎么进入、操作、观察和记录。公开示例以设置页面为例，查到功能入口、实际执行命令、成功或失败标志以及证据文件。应用行为变化时要更新地图。[她的功能地图演讲](https://www.youtube.com/watch?v=O_zcc6Xl12g&t=580s) · [公开示例仓库](https://github.com/poteto/verification-skill-example)
2. **项目级控制工具。** 能复用已有 test harness 就先复用，再按应用选择浏览器/CDP、TTY 或 HTTP。`/create-verification-skill` 在公开插件中生成 `.cursor/skills/verify-<app>/`，写清 Launch、Doctor、Drive、Evidence、Cleanup，并跑一次完整验收来证明它自己能工作。可组合命令、清楚的 `--help`、可读报错、JSON 输出和一致的测试数据能减少每次试探。[生成验证技能](https://github.com/cursor/plugins/blob/b7b93c36be9bcc36a74db438e0fd385d660bc559/pstack/skills/create-verification-skill/SKILL.md) · [验收指南](https://github.com/cursor/plugins/blob/b7b93c36be9bcc36a74db438e0fd385d660bc559/pstack/docs/guide/06-verify-and-ship.md)
3. **持续验证检查本身。** `/maintain-verification-skill` 先结合代码逐项审功能地图，再跑实际路径，将结果明确为 `clean`、`changed` 或 `blocked`。找到产品回归时单独报告。形式验证挑一个会伤害用户的性质，明确边界，再在故意破坏的版本上确认检查确实能失败。`/statechart` 把用户看到的状态转移连接到测试或真机录像。[验收指南](https://github.com/cursor/plugins/blob/b7b93c36be9bcc36a74db438e0fd385d660bc559/pstack/docs/guide/06-verify-and-ship.md) · [形式验证演讲片段](https://www.youtube.com/watch?v=O_zcc6Xl12g&t=650s)

### 把证据绑定到要交付的版本

**本仓 Codex 适配。** 在动笔前先[了解目标社区的交流习惯](docs/delivery.md#了解目标社区的交流习惯)。目标仓的贡献要求和真实交流决定公开稿的写法。下述公开 pstack 的标题和分节只作内部检查参考。

- **PR 写给下一个行动者。** 公开 `worker.md` 使用 `type(scope): subject` 的标题，正文建议最多 40 行，以 Why、What changed、Scope、Tradeoffs、Blast Radius、Verification 为骨架，长日志或产物链接放到附件或评论。这个规则要求执行者交可审 PR。早期 Benny 的可选产出是带证据的草稿 PR，服务于另一个维护场景。[公开 worker 简报](https://github.com/cursor/plugins/blob/b7b93c36be9bcc36a74db438e0fd385d660bc559/pstack/skills/poteto-mode/worker.md) · [Benny 源码](https://github.com/cursor/plugins/tree/b7b93c36be9bcc36a74db438e0fd385d660bc559/pstack/automations/benny)
- **PR 的边界由将来怎样查错和回退决定。** 在 8 月 12 日与 Colin Matthews 的工作坊里，Lauren 回答了观众关于 PR 大小的问题。她说自己不知道平均行数，也没给 agent 规定行数上限。她希望以后翻 Git 历史时，每个 PR 能单独解释一项变化；出了问题，可以定位并撤回那一项。一个删除大量旧文件的 PR 也可能只做了一件事。[Maven 工作坊，38:38 起「Managing PR Sizes」](https://maven.com/p/e23d9c/how-cursor-turned-ai-agents-into-better-engineers)

- **将等 CI、审证据与获准合并看成独立状态。** `Babysit` 把 PR 推到 merge-ready。`Shipping` 只交付已获验证的连续 PR，栈底有缺口就停住。`Autopilot-full` 用一组执行者作首次验收，之后要依变更重验。小改、冲突修复或 rebase 需要新核验。行为变化、重设计或大改需更完整的重验。证据和 CI 门槛与实际要落地的版本相连。[Babysit](https://github.com/cursor/plugins/blob/b7b93c36be9bcc36a74db438e0fd385d660bc559/pstack/skills/poteto-mode/playbooks/babysit.md) · [Shipping](https://github.com/cursor/plugins/blob/b7b93c36be9bcc36a74db438e0fd385d660bc559/pstack/skills/poteto-mode/playbooks/shipping.md) · [Autopilot-full](https://github.com/cursor/plugins/blob/b7b93c36be9bcc36a74db438e0fd385d660bc559/pstack/skills/poteto-mode/playbooks/autopilot-full.md)
- **按证据质量分流。** 可复现的回归继续修，过期或只影响旧版本的报告用对应版本验证，条件不足就返回可供重试的复现记录。范围或风险超过约定时保留人工决策。她在 YC 访谈尤其指出基础设施、数据库和部署可以继续让人参与。[YC 访谈 47:33 起](https://www.youtube.com/watch?v=y1-9yeYLJUo&t=2853s) · [发布前核验指南](https://github.com/cursor/plugins/blob/b7b93c36be9bcc36a74db438e0fd385d660bc559/pstack/docs/guide/06-verify-and-ship.md)

<a id="overnight"></a>

### 无人值守、次日回看与接续

- **开始前说清四件事。** 目标、能判定的完成条件、执行与合并权限、真正卡住时如何停。独立环境和合适的真实工具到位，再交长任务。`/loop` 是 Cursor 的唤醒机制，pstack 负责定义每轮工作及证据。迭代流程是检查目标 → 做最小的有依据改动 → 实测 → 保留有效的改动或撤回失败尝试 → 追加一行记录。没有新证据时，重查假设比放宽目标更有用。[无人值守指南](https://github.com/cursor/plugins/blob/b7b93c36be9bcc36a74db438e0fd385d660bc559/pstack/docs/guide/07-overnight.md)
- **回来先看可疑决定。** `/show-me-your-work` 把时间、阶段、决定、理由、证据位置和结果追加到 `decisions.tsv` 或 `.audit/` 下。按公开指南，另一个模型家族核对关键记录与原对话，指出需关注的决定。`/ketchup` 是更短的只读接续，告诉她完成了什么、证据在哪里、现在需要她决定什么。她在访谈也说，会抽查已合并记录，把重复问题修回环境。固定的晨检时点和每次评审人数依场景而变。[无人值守指南](https://github.com/cursor/plugins/blob/b7b93c36be9bcc36a74db438e0fd385d660bc559/pstack/docs/guide/07-overnight.md) · [Matt Pocock 访谈 49:14、53:37](https://www.youtube.com/watch?v=MN9dGgmLyso&t=2954s)
- **中断后接上证据。** `Pause safely` 保存工作状态、WIP 和下一步。`Session pickup` 读先前对话、决策和 Git 实际状态，判断完成项、待办和接续点，对影响结论的继承主张从真实产物抽查。[接续工作源文件](https://github.com/cursor/plugins/blob/b7b93c36be9bcc36a74db438e0fd385d660bc559/pstack/skills/poteto-mode/playbooks/session-pickup.md)

<a id="verification"></a>

## 她怎样验证工作并逐步放权

她的倒金字塔按可强制的程度和边际成本安排工程投入。**先改代码结构和 API，让下一次容易用对。** 条件仍可写错时，用类型、lint、测试或 CI 尽早拦截。再按问题选择运行验证、性质测试或形式验证。把意图、启发式做法和取舍写进文字或 skill。把难以编码的判断留给人。在她的顺序里，任务能独立跑通、证据可审、出错能停，自动化才往上一档。 [倒金字塔现场演讲 02:07 起](https://www.youtube.com/watch?v=O_zcc6Xl12g&t=127s) · [《Loops You Can Trust》末节](https://threadnavigator.com/thread/2069824386283319343/)

### Benny 把用户报告变成可检查的改动

早期的 Benny 是 Cursor 维护实践。它从员工内测的 Slack 报告中提取版本、截图和复现路径，查询重复报告、代码历史和设计记录，证据不足时追问。她后来描述的维护循环要求复现阶段在真实构建里两次进入同一个错误状态并录下证据。根因明朗时，修复阶段用相同路径比对修改前后，再开带视频的草稿 PR。即使已经有人开过 PR，复现阶段也可以验证它是否解决原报告。预期行为、未能复现和风险过高各自有明确的停止条件。学习重点是让证据随任务走，接手的人可以只检查关键差异。 [《How I Use Cursor》Benny 一节](https://pstack.ganhai.cloud/en/from-poteto/how-i-use-cursor-zh/) · [《Loops You Can Trust》自动化一节](https://threadnavigator.com/thread/2069824386283319343/)

她在 8 月的工作坊里讲过一个已经修好的缺陷。Benny 复现了用户报告的故障，又确认 `main` 已经有修复。Lauren 据此判断，下一步是发一个包含已有修复的构建。演示没有给出复现所用的准确版本。[Maven 工作坊，26:34 起「Scaling Verification」](https://maven.com/p/e23d9c/how-cursor-turned-ai-agents-into-better-engineers)

公开 Benny 实现把这件事分成两个自动化。分诊者把频道、原帖 ID 与永久链接固定下来，查阅版本、环境、频次、期望、实际表现、附件和已存在的修复，只在清楚的新缺陷上开可追溯工单。复现者等来自指定分诊身份的验收标记，仅继续缺陷或性能报告。看到别人已接手时停止，有现成 PR 或提交时转入核验路径。两边都由协调者在原线程回报，委派出去的调查只带回证据。这个公开包默认未启用，需要具体应用的验证入口和配置。[Benny 公开说明](https://github.com/cursor/plugins/blob/b7b93c36be9bcc36a74db438e0fd385d660bc559/pstack/automations/benny/README.md) · [分诊步骤](https://github.com/cursor/plugins/blob/b7b93c36be9bcc36a74db438e0fd385d660bc559/pstack/automations/benny/skills/triage-issue-reports/SKILL.md) · [复现步骤](https://github.com/cursor/plugins/blob/b7b93c36be9bcc36a74db438e0fd385d660bc559/pstack/automations/benny/skills/reproduce-and-fix-issues/SKILL.md)

### StyleX 迁移暴露了验证的边界

她回忆，共享 UI 库第一次大迁移产生了近 40 万行的 PR，其中很多是生成的验证材料。确定性的脚本比较旧 SCSS 和新 StyleX 的计算样式，捕获的状态达到视觉一致，生成 CSS 从 3 万多行降到约 6 千行。团队实用后还是遇到层叠顺序、全局样式使用方及选择器优先级问题。她把这些失败前移成筛选和检查条件，把迁移单位改成一个叶子组件，覆盖多主题和交互状态，让另一 agent 检查成对证据，构建或视觉检查失败就停。这个案例里，**验证的价值由覆盖的行为决定，证据文件的体量无法补回遗漏的行为。** [《Loops You Can Trust》StyleX 复盘](https://threadnavigator.com/thread/2069824386283319343/)

### Dune 将反复收到的审查意见变成代码约束

Grok Bot 客户端框架 Dune 把 Electron 主进程和渲染器放进明确的顶层目录，通过依赖分析和 lint 拦住跨边界导入。Grok Bot 团队还把 React `useEffect` 限在指定的框架 API，把常见误用挡在产品代码之外。目录让规则容易被看到，自动检查在违反规则时给出即时反馈。面向真实交互，她还使用一份功能地图说明用户从哪里进入功能、该验证什么，再由可复用的 CLI 执行并截图或录制。演讲另举了 TLA+ 检查跨设备通知、Lean 检查虚拟滚动算法属性，以及 Bombadil 做 UI 性质测试的例子。每种检查回答的是不同问题，产品表现仍看真实运行证据。 [Dune 演讲 05:00 起](https://www.youtube.com/watch?v=O_zcc6Xl12g&t=300s) · [运行与形式验证 09:40 起](https://www.youtube.com/watch?v=O_zcc6Xl12g&t=580s)

她用 Cursor 的卡顿解释了为什么要连示例代码一起改。VS Code 的命令式代码与 React 的声明式更新难以协调时，agent 会用 `setTimeout`、`requestAnimationFrame` 等推迟执行，并留下注释说明这一次为什么合理。下一个 agent 又从这些例子学会同样的写法。大量计时器被反复创建、销毁，垃圾回收让用户感到停顿。她介绍 Grok Bot 的做法时说，团队把指导移到 lint 的错误信息里，让 agent 在触发规则的那一行看到要追查什么。她口中的「约 99% 的注释被禁」描述的是该团队的代码约束。[AI Engineer，06:56–09:40](https://www.youtube.com/watch?v=O_zcc6Xl12g&t=416s) · [主办方对计时器问题的记录](https://ai.engineer/talks/O_zcc6Xl12g-all-code-is-slop-except-mine)

## 用过一次以后，她怎么改进环境

在 Maven 工作坊里，她讲了 `/how` 的起点。一次 bug 调查中，agent 很肯定地指出了原因，她展开工具调用却发现，它根本没有读到受影响的代码。后来改 skill 时，她让协调者先写下什么行为算通过，再把同样的任务交给各自在普通目录里工作的执行者。目录名称避免暗示「你正在被考试」，因为她担心被试察觉后会改变行为。她优先看自己常用模型的实际表现，也提议用另一模型复查评分。这个办法检验的是调查行为是否改善；一次评分不能替代对调用记录、文件和运行结果的核对。[Maven 工作坊，16:20 起「Introducing PStack」、20:04 起「Maintaining Agent Skills」](https://maven.com/p/e23d9c/how-cursor-turned-ai-agents-into-better-engineers)

- **`/reflect` 回看一次任务。** 读对话和处理轨迹，只留下会改变后续行为的观察。决定是否更新指引时，可以用目标行为复验。公开文档建议先从普通提示起步，重复失败出现后再加检查。[定制指南](https://github.com/cursor/plugins/blob/b7b93c36be9bcc36a74db438e0fd385d660bc559/pstack/docs/guide/09-make-it-yours.md)
- **`/correct` 处理跨任务的重复错误。** 在提交、回滚和评审里找同类问题，按能否由架构、类型/lint/CI、测试、文字规则解决来选最低维护成本的做法。新检查应能拦到一个真实的旧错误。她称这个工作角色为给代码库做维护和整形。[定制指南](https://github.com/cursor/plugins/blob/b7b93c36be9bcc36a74db438e0fd385d660bc559/pstack/docs/guide/09-make-it-yours.md) · [演讲 06:56 起](https://www.youtube.com/watch?v=O_zcc6Xl12g&t=416s)
- **`/automate-me` 提取可重复偏好。** 公开实现从当前工作区的近期对话查找一致偏好，和用户确认，再汇成个人 mode。对一个正式 skill 的变更，使用同一案例比较两种输出，让评估者在不知道版本的情况下打分，附能重复的证据。这个工具代表她公开提供的一种做法，采用与否取决于是否已有真实重复瓶颈。[定制指南](https://github.com/cursor/plugins/blob/b7b93c36be9bcc36a74db438e0fd385d660bc559/pstack/docs/guide/09-make-it-yours.md)

她在 11 月 25 日（UTC）读完 Will Larson 的工程复盘后，补充了一个选择改进对象的办法：隔一段时间回头找出哪一步仍然必须由人看过才能继续，再判断是否值得让代码或 agent 接手。她没有规定复盘周期。用在本仓时，最容易观察的是实际发生过的人工动作，例如上一轮报告缺一个合计、人必须回查并纠正链接；哪些环节值得改，可以从这些记录往回找。[Lauren 的原帖](https://x.com/poteto/status/2125657724126138682) · [本仓交接记录](experiments/offline-handoff.md#2026-11-28-在线对照)

### 24 条公开原则索引

| 主题 | 原则与它想改变的动作 |
|---|---|
| 做多少、从哪里下手 | **Laziness Protocol** 只做足以解决问题的改动。**Foundational Thinking** 先定数据结构。**Redesign from First Principles** 让新增约束成为设计的一部分。**Attack the Premise** 两次在相同前提下失败就直接检验前提。**Subtract Before You Add** 先减再加。**Minimize Reader Load** 降低必记状态和层数。**Outcome-Oriented Execution** 分阶段收敛到目标形状。**Experience First** 优先用户体验。**Exhaust the Design Space** 用小原型探索重要分歧。**Build the Lever** 把实施或验证做成别人能重跑的工具。 |
| 数据、边界、共享状态 | **Model the Domain** 用结构表达领域。**Boundary Discipline** 在边界校验。**Type System Discipline** 通过类型约束不合法状态。**Make Operations Idempotent** 让重试收敛到同一终态。**Migrate Callers Then Delete Legacy APIs** 切完调用方后清掉旧内部入口。**Separate Before Serializing Shared State** 优先消除共享写入。 |
| 什么算证据 | **Prove It Works** 跑真实产物。**Fix Root Causes** 追到最早发生问题的地方。**Sequence Work into Verifiable Units** 每个小步骤有验收。**Test Behavior, Not Implementation** 测可观察行为。**Explain the Number** 解释指标到底测了什么以及限制。 |
| 委派和长期改进 | **Guard the Context Window** 让主线程保留关键上下文。**Never Block on the Human** 在既有授权内推进可逆工作。**Encode Lessons in Structure** 把反复发生的错误交给代码结构或可执行检查。 |

[24 条原则源码与说明](https://github.com/cursor/plugins/blob/b7b93c36be9bcc36a74db438e0fd385d660bc559/pstack/docs/guide/08-principles.md)

### 常用技能从哪里查

| 工作 | 命令 |
|---|---|
| 准备和理解 | `/sharpen`、`/reframe`、`/in-your-own-words`、`/how`、`/why`、`/teach`、`/recall` |
| 设计和组织 | `/architect`、`/arena`、`/swarm`、`/interrogate`、`/figure-it-out` |
| 实现和表达 | `/tdd`、`/typescript-best-practices`、`/no-comments`、`/unslop`、`/technical-writing`、`/bro`、`/make-bot-ui` |
| 核验 | `/blast-radius`、`/benchmark-checklist`、`/create-verification-skill`、`/maintain-verification-skill`、`/create-formal-verification-skill`、`/maintain-formal-verification-skill`、`/statechart` |
| 接手和改进 | `/show-me-your-work`、`/ketchup`、`/ketchup-video`、`/reflect`、`/correct`、`/automate-me` |
| 全局入口 | `/poteto-mode`、`/setup-pstack`、`/poteto-help` |

`/loop` 来自 Cursor。`control-ui`、`control-cli` 和 `/deslop` 在快照的路由里从 `cursor-team-kit` 调用。`poteto-agent` 是工作委派包装，`Comment Sicko` 是用于检查注释的只读子 agent。让协调者自己运行 playbook，子 agent 拿到具体步骤和边界。 [技能目录](https://github.com/cursor/plugins/tree/b7b93c36be9bcc36a74db438e0fd385d660bc559/pstack/skills) · [路由和子 agent](https://github.com/cursor/plugins/blob/b7b93c36be9bcc36a74db438e0fd385d660bc559/pstack/README.md#the-poteto-agent-and-comment-sicko-subagents)

## 写作、学习和生活里公开过的做法

- **保留自己喜欢亲自做的部分。** 在《Coding is dead, long live Coding》里，她回忆读高中时开始编程，曾逐行琢磨程序能否更优雅、更快。转向 agent 后，仍然吸引她的是把脑中清楚的想法做出来，以及让过去没有编程训练的人也能尝到创造的乐趣。这是她对工作的个人取向。对应到上面的功能案例，她愿意把实现交出去，自己反复看原型并决定哪种体验值得发布。[本人原文](https://x.com/poteto/status/2103571281014861957) · [可读全文](https://pstack.ganhai.cloud/en/from-poteto/coding-is-dead-long-live-coding-zh/)
- **把写作用于思考。** 她通常用键盘亲自写给人看的表达，让 agent 帮忙找资料、做会议记录或起草给其他 agent 看的说明。她也会用语音快速交代一件事的背景和隐性规则，再请 bot 复述。在她自己的体验里，语音适合倾倒信息，亲手把观点写成句子则迫使她想清楚究竟在说什么。她当经理时会带小本子记会议，2026 年 10 月说自己如今很少这样做。 [Lauren 的写作帖与回覆](https://x.com/poteto/status/2109885001584292091) · [Matt Palmer 问答 31:08](https://www.youtube.com/watch?v=doLKqG8TefU&t=1868s)
- **从能做起来的小东西学，再向下追一层。** 她早年看网页源码、用论坛和教程，学习 Ember 时把自己解决的具体问题写成博文。2020 年她建议先做出可运行的小项目，再回头追框架和语言原理。2026 年她推荐把 AI 当苏格拉底式导师，并说反复搭同一个小项目，每次都能暴露新的理解缺口。在《Loops You Can Trust》她明确推荐 Andy Grove 的《High Output Management》，并把书里的管理杠杆概念用于她的工作。公开资料能核实这些做法与推荐，尚无她固定的每日阅读时段或逐篇笔记格式。 [The Changelog #386](https://changelog.com/podcast/386) · [Software Sessions 10:29](https://www.softwaresessions.com/episodes/senior-engineers-and-baby-managers/) · [Matt Palmer 问答 1:10:42](https://www.youtube.com/watch?v=doLKqG8TefU&t=4242s) · [Loops You Can Trust](https://threadnavigator.com/thread/2069824386283319343/)
- **公开分享学习，也亲自练表达。** Lauren 写 Ember 时已经开始公开记录实作过程，组织者看到了笔记并鼓励她投稿。第一次获选演讲后，她按日期倒推三个月、花许多小时练习，上台的头几分钟仍然发抖。尝试管理也有类似的可逆性思维，她预留回到工程的选择，并每年重问这个岗位是否仍然吸引她，最终选择回 IC。 [I Am Still Learning](https://www.no.lol/2017-05-30-i-am-still-learning/) · [首场演讲回忆 31:55](https://changelog.com/podcast/386#t=31:55) · [Does It Spark Joy?](https://www.no.lol/2020-01-17-does-it-spark-joy/)
- **长期职责和临时任务分开。** 她把偶发的转卖交给临时 bot，经常需要的写作协助才留给固定 bot。独立角色也意味着更多沟通、上下文和定时任务成本。[她谈长期与临时 bot，19:38](https://www.youtube.com/watch?v=doLKqG8TefU&t=1178s)

## 她怎么走到今天的工作模式

Lauren Tan（@poteto）曾在 Netflix 做工程管理，随后回到一线工程。2024 年她以 React 团队成员身份发布 React Compiler Beta。2026 年 11 月 AI Engineer 大会议程将她列为 SpaceXSI Principal Engineer。YC 的访谈确认，她和 Roman Ugarte 属于把 Grok Bot 从第一行代码推进到发布的核心团队。 [Lauren 的职业复盘](https://www.no.lol/2020-01-17-does-it-spark-joy/) · [React 官方公告](https://react.dev/blog/2024/10/21/react-compiler-beta-release) · [AI Engineer 大会议程](https://ai.engineer/code/2026?view=companies) · [YC 原访谈 00:28 起](https://www.youtube.com/watch?v=y1-9yeYLJUo&t=28s)

| 2026 年 | 她当时遇到的问题 | 做法为什么变了 |
|---|---|---|
| 3 月底至春季 | 加入 Cursor 后接手 Agents Window 的性能问题。她得亲自抓 CPU profile 和堆快照，再把结果转给 agent | 做了 `/control-glass`，让 agent 能跑开发构建并自己抓相同信号。为并行任务隔离工作树、构建、端口和应用状态后，仍发现大量可运行但难维护的修改。开始把反复出现的失败提炼成可复用的检查和工作方式。 [《How I Use Cursor》原文镜像](https://pstack.ganhai.cloud/en/from-poteto/how-i-use-cursor-zh/) · [Matt Pocock 访谈 15:12 起](https://www.youtube.com/watch?v=MN9dGgmLyso&t=912s) |
| 5–6 月 | 修代码变快，反馈分类、追问、复现和手动发起任务仍占用她的注意力 | 5 月将 pstack 合入 Cursor 的公开插件仓库。她写下 Benny 的早期维护流程，并描述以 Slack 事件触发筛查、复现和修复，各步传递同一批证据。 [pstack 初次合入](https://github.com/cursor/plugins/pull/73) · [《How I Use Cursor》Benny 一节](https://pstack.ganhai.cloud/en/from-poteto/how-i-use-cursor-zh/) · [《Loops You Can Trust》原文镜像](https://threadnavigator.com/thread/2069824386283319343/) |
| 8–10 月 | Grok Bot 在 8 月公开测试。项目扩大后，任务越来越依赖分散在不同工具里的真实背景 | 她把 Grok Bot 用作外循环，从 Slack、X、Linear 等入口收集真实反馈和需求，把工作交给 Cursor Projects 协调执行。pstack 指南则明确了内循环的做法，包括让 agent 先复述意图、查历史、写小原型和跑真实验证。 [Cursor 的公测公告](https://forum.cursor.com/t/introducing-grok-bot/168053) · [pstack 指南第二篇原文镜像](https://threadnavigator.com/thread/2097732320606507506/) · [Matt Pocock 访谈 35:08 起](https://www.youtube.com/watch?v=MN9dGgmLyso&t=2108s) |
| 11 月 | 等人逐行审每个常规修复的代价过高，代码更快产出后，仍需决定怎样的体验值得上线 | 她讲解了 Grok Bot 的内置架构约束、可执行检查和运行验证，展示新版本触发实际应用测试及自动修复的例子。她在 YC 访谈里说，个人的这套自动化主要投向维护、性能和用户报告的 bug，由此腾出时间思考产品体验。 [AI Engineer 演讲 15:11 起](https://www.youtube.com/watch?v=O_zcc6Xl12g&t=911s) · [YC 原访谈 55:05 起](https://www.youtube.com/watch?v=y1-9yeYLJUo&t=3305s) |

## 产量、质量与代价的证据

- **个人产量。** 她 9 月发帖的标题写约 2,500 个 PR，同帖视频口头说约 2,000。11 月 AI Engineer 演讲报告个人上一月约 3,000 个 PR 入生产。11 月 YC 访谈里的约 4,000 由主持人和同事 Roman Ugarte 提及，Roman 的措辞是提出 PR（putting up），没有说全部合入或进入生产。几处数字缺少统一统计口径，适合读成不同公开场合下的规模描述。她在访谈里说其中大量是维护。 [Lauren 的 9 月原帖](https://x.com/poteto/status/2102050467505430555) · [11 月演讲 00:42 起](https://www.youtube.com/watch?v=O_zcc6Xl12g&t=42s) · [YC 原访谈 52:20 起](https://www.youtube.com/watch?v=y1-9yeYLJUo&t=3140s) · [Matt Pocock 访谈 45:51 起](https://www.youtube.com/watch?v=MN9dGgmLyso&t=2751s)
- **团队质量。** 同一场 AI Engineer 演讲中，她回顾团队单月约 11,000 个 PR 入生产，稳定客户端约每天发一次，回滚率约 0.5%。她同时称相对上线时启动、打字和聊天切换等体验有所改善。回滚率只覆盖采用回滚处理的问题，后续追加补丁、未发现问题等没有计入。报告中的体验对比未公开测量细节、人工复核时间或总算力账单，因此无法估算每个有效改动的成本，或单独归因给 agent 或某项检查。 [演讲 13:32 起](https://www.youtube.com/watch?v=O_zcc6Xl12g&t=812s) · [主办方分章整理及录像](https://ai.engineer/talks/O_zcc6Xl12g-all-code-is-slop-except-mine)
- **验证成本。** 她的原话是自己大多数 token 用在验证。演讲里的 70% 来自另一位工程师 Cindy Sridharan 的自述。她自己也提醒过多 agent，尤其多个前沿模型，会用掉大量昂贵 token。 [演讲 11:51 起](https://www.youtube.com/watch?v=O_zcc6Xl12g&t=711s) · [《How I Use Cursor》文末](https://pstack.ganhai.cloud/en/from-poteto/how-i-use-cursor-zh/)
- **评审方式在变。** 她在 11 月公开表示，脱离实际运行的泛化对抗式代码审查容易耗掉 token 来挑小毛病。她减少让 pstack 默认走 `/interrogate` 的频率，偏向投入实测与形式验证。快照里这个命令仍可用，针对争议设计或特定失败假设的独立验证也仍有用。[Lauren 的更新原帖](https://x.com/poteto/status/2117437607940681849) · [公开设计指南](https://github.com/cursor/plugins/blob/b7b93c36be9bcc36a74db438e0fd385d660bc559/pstack/docs/guide/04-design.md)

## 哪些行为值得复刻

下面的观察项是本仓库提出的判据。它们对应 Lauren 公开展示的行为，可用来判断另一种宿主还原到了哪一层。

| 行为 | 能看见的证据 |
| --- | --- |
| 原始意图跨角色传递 | 执行者能找到最初的帖子和当前限制，说明哪一条新意见改变了它将要交付的东西。 |
| 人能在判断最便宜时介入 | 在大规模实现或合并前，有实际画面、原表或小原型交给提出问题的人。他在原地补充意见后，同一个项目回传修改后的产物。 |
| 执行者能自己取证 | 一条可复现的旧问题在同一入口留下修前失败、修后成功。输入不足时，返回可供下一次复现的条件。 |
| 离开后还会发生下一步 | 最初执行者交付后，负责人真的检验结果、提出补充工作，再把最新证据带回原任务。各步的时间与产物可核对。 |
| 重复纠正降低后续成本 | 找到一个旧错误，新的 API、lint 或测试能让相同误用无法通过，并允许正确输入继续工作。 |

### 用她公开的原件复刻一次

选择一个有真实反馈、自己也能独立验收的小项目。下面的四步把公开材料串成一个练习。

1. **挑一条你自己会验的反馈。** 保存原帖、输入或录像，亲手走一遍。记下从哪进入、看到什么、怎样才叫修好。她早期调 Cursor 性能时，最先移交给 agent 的就是自己反复打开开发工具、采集 profile 的能力。[How I Use Cursor，本人文章](https://x.com/poteto/status/2058975157503570132) · [英文全文](https://pstack.ganhai.cloud/en/from-poteto/how-i-use-cursor-zh/)
2. **把同一条验证路径交给一个 worker。** Cursor 中用 `/add-plugin pstack`，用 `/setup-pstack` 选择模型，然后在一项具体任务上选 `/poteto-mode`。让 worker 在能启动项目的环境运行真实入口，先取失败证据，再按同样条件验证修改。她的公开 Atlas 仓库展示功能地图怎么写，里面的应用是虚构的，驱动脚本刻意省略。自己的项目要提供真正能执行的命令或 UI 入口。[固定版本 README](https://raw.githubusercontent.com/cursor/plugins/b7b93c36be9bcc36a74db438e0fd385d660bc559/pstack/README.md) · [Lauren 的功能地图样例](https://github.com/poteto/verification-skill-example)
3. **接入她用来分派和跟进工作的角色。** 可在 Grok Bot 导入她署名的 Engineering Lead，指定仓库、反馈出处、应回报到哪里、谁决定合并。把原帖和验收交给它，一次性任务可派一个 Cloud Agent。有持续反馈和多项依赖时可交给 Cursor Project。它跟进旧任务、CI 和待解决的意见，结束时把证据带回原处。Dr Eggbot 是她用来设计新角色的可选入口。[Engineering Lead 原模板](https://x.ai/bot/marketplace/bots/engineering-lead) · [Dr Eggbot 原模板](https://x.ai/bot/marketplace/bots/dr-eggbot-v2) · [Cursor Projects](https://cursor.com/blog/projects)
4. **先手动走通，再决定哪一步值得自动触发。** 故意给一次资料不足的报告，看 bot 能否带回具体缺口。换一条确实可复现的，看接手人能否凭它的证据判断修复结果。同类输入反复出现，才值得接定时或消息事件。新功能可以提早回传原型。已有稳定验收的维护项才讨论自动合并。这一步的选择保留了她按任务积累信任的做法。[Loops You Can Trust](https://threadnavigator.com/thread/2069824386283319343/) · [Automate Anything with Grok Bot](https://x.com/poteto/status/2123159537016533493)

把其中两种判断带到 Codex 的过程已单独记录。一是首版交回来后把改变的验收条件交给原任务，二是拿模糊投诉比较有无额外提问指引的实际输出。[云端首版与返工](experiments/prototype-feedback/README.md) · [四条派单的对照](experiments/reframe-comparison.md)

## 从哪里看原始材料

| 想理解的事情 | 先看哪一段 |
| --- | --- |
| 她和产品同事如何用原型交流 | 从收到 X 视频到在 Slack 查看真实交互的演示。[YC 22:56–27:29](https://www.youtube.com/watch?v=y1-9yeYLJUo&t=1376s) |
| 为什么让 agent 在合并前运行真实应用 | Dune、lint、功能地图、运行证明和验证成本的现场演讲。[AI Engineer 05:00 起](https://www.youtube.com/watch?v=O_zcc6Xl12g&t=300s) |
| 怎么交代调查、原型和验证 | Lauren 的三篇长文，可以先看 StyleX 返工，再读两篇 pstack 指南。[Loops You Can Trust](https://x.com/poteto/status/2069824386283319343) · [pstack 上篇](https://x.com/poteto/status/2094457600259842065) · [pstack 下篇](https://x.com/poteto/status/2097732320606507506) |
| 怎样照着她操作 | 角色如何派活、外部信息怎样回到工程项目，以及一次公开教学。[Peter Yang 25:22 起](https://www.youtube.com/watch?v=xZ5TEaleUdg&t=1522s) · [Matt Pocock 42:09 起](https://www.youtube.com/watch?v=MN9dGgmLyso&t=2529s) · [Maven 工作坊](https://maven.com/p/e23d9c/how-cursor-turned-ai-agents-into-better-engineers) |
| 怎样教一个 bot 做非编程工作 | 口述自己实际怎么判断，指定能观察结果的反馈源，最后再设触发器。[Automate Anything with Grok Bot](https://x.com/poteto/status/2123159537016533493) |
