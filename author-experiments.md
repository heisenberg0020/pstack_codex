# Lauren 怎样验证一条工作指令值得留下

## 先用三种真问题试一句新指令

2026 年 11 月 24 日香港时间，Lauren 先后合入两次修改。第一版 `/reframe` 帮人给一个讲不清楚的问题找到专业词汇。每个术语都要对应用户材料中的具体部分，说明它能让人提出什么新要求。借邻近领域的做法时，要指出类比在哪里失效。最后逐条打开引用，确认原文确实这样使用该术语。[第一版 PR #1324](https://github.com/cursor/plugins/pull/1324) · [合入版本 2dd5c0c](https://github.com/cursor/plugins/blob/2dd5c0ccc5b207dc23a69759871a35954082cbf7/pstack/skills/reframe/SKILL.md)

她在 PR 中记录了怎样试。媒体播放器的状态、模型检查太慢、四处命令文档写法不一致，各用新的 agent 跑一次，分别得到 10、8、9 个术语。她另外让 agent 打开所有引文，报告 42 条均能确认。她还试过让邻近领域先于术语出现，以及保留未核实引文并标注。几种写法在她观察的指标上没有差别，于是选择先讲术语、删掉未确认引文。这里的数字是作者在这三例上的记录，不能估计换题后的引文准确率。[作者的 Verification 记录](https://github.com/cursor/plugins/pull/1324)

两个多小时后，第二次修改处理了一个更早的判断。描述很含糊时，agent 可能围着错误的问题教出整套词。新指令先给两三个可能的问题，为每个问题写出能和其他解释区分开的迹象，再说明为什么最看好其中一个。Lauren 报告用三个模糊提示重试过这一点。[PR #1326](https://github.com/cursor/plugins/pull/1326) · [合入版本 9e278fe，第 7–16 行](https://github.com/cursor/plugins/blob/9e278fe4d4ecd8bfe98b1b79bf4be662efb338cc/pstack/skills/reframe/SKILL.md#L7-L16)

## 给 Codex 的两句话

- 拿到「这个链接打不开」时，可以说「列出两三个可能的原因，各给一个能区分它们的观察。先实际打开原链接，再对照同一账号中任务卡的真实地址。」这是按上游 0.15.48 的方法改写的例子。实验时随附的 0.15.44 有 `sharpen` 和 `reflect`，没有 `reframe`。其中 `sharpen` 已要求用原型解决可实测的选项，把需要产品偏好的选择留给人。[本仓 sharpen 原文](vendor/pstack/skills/sharpen/SKILL.md#L7-L16)
- 改工作指令时，可以说「挑几条实际出过问题的输入，用新对话分别跑旧版和新版。先约定哪种变化算有用，再由另一位执行者查原件。列出没有改善的地方。」比较提示措辞时，保存两份输出和实际查过的出处，才看得出改动改变了什么。[作者的两个试写版本](https://github.com/cursor/plugins/pull/1324)

## 哪些做法取决于版本

类似的取舍也发生在 `/how`：它的多执行者探索有版本边界，主手册列出了新旧实现和当前调用方式。[如何追查现状和历史](workflow.md#lauren-怎么理解问题再动手)

2 月的 Brainmaxxing 给 Claude Code 使用。一次纠正可以写进对应技能、作为项目知识保存、交给机械检查，或列为后续工作。积累一批后再清理过期或重复笔记。归纳新原则至少要有两条笔记支持，还要能导向行动。3 月的 Noodle 研究调度，默认先完成最高优先级的一项计划，共用基础工作可并行；失败事件供调度者判断，重复失败可以拆小。这些是两个早期项目的具体规则。11 月的固定 Codex 适配里，`reflect` 把发现分成采纳、拒绝和待办，能由脚本保证的内容进入待办，改技能前让操作者审阅。[Brainmaxxing 分流](https://github.com/poteto/brainmaxxing/blob/ec4d8e43dee639d6f5d94aed3ca16af7b298ecfc/.agents/skills/reflect/SKILL.md#L13-L50) · [清理与归纳](https://github.com/poteto/brainmaxxing/blob/ec4d8e43dee639d6f5d94aed3ca16af7b298ecfc/.agents/skills/meditate/SKILL.md#L23-L58) · [Noodle 调度](https://github.com/poteto/noodle/blob/82d2921c52370f23f29086de81ccfb600939c037/.agents/skills/schedule/SKILL.md#L15-L75) · [本仓 reflect 原文](vendor/pstack/skills/reflect/SKILL.md#L11-L19)

本仓用两道排班导出问题做了四次独立派单试验，单独考察那句区分可能解释的提示。[原始回答、匿名评阅与限制](experiments/reframe-comparison.md)
