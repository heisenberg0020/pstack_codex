# 在 Grok Bot 之前，Lauren 怎样作工程判断

## 哪些问题值得先问人

Lauren 在 2020 年的访谈里回顾自己刚接项目就写原型的习惯。有些需求只要和客户谈半小时，就能发现自己的假设错了。她举例，几周后才拿成品给客户看，就可能整段返工。她也讲过相反的情形。在 Netflix 与经理意见不同时，经理给她空间做原型或写文档，再回来一起比较，允许结论是证据不足。交给 dot 时，可以先让它找用户原话，标出影响验收的那一个未知条件。原帖说清了想要的行为，就直接演示。如果还不知道谁会用它、用来做什么，先问清楚往往更省时。[Software Sessions 本人访谈，15:36、27:34 起](https://www.softwaresessions.com/episodes/senior-engineers-and-baby-managers/#transcript)

## 同一项改动，谁需要什么证据

在 TSConf 2019 的 TypeScript 演讲中，她举例说，同事可能害怕一次重构带来新缺陷，经理则可能更关心交付速度和用户满意度。推动团队采用工具时，她建议先弄清各自的困扰，只争取解决当前问题所需的范围。对应到 Codex，一个原型可以有两种看法。请执行者给工程同事一个可重跑的失败样例，给产品同事一段能看出用户操作发生何种变化的演示。两份证据回答各自的疑问。[本人讲稿，第 34–39、45–59 页](https://speakerdeck.com/poteto/tsconf-2019-just-use-any-how-to-win-colleagues-and-influence-your-boss?slide=45)

## 什么时候可以扩大使用范围

Lauren 在 EmberConf 2017 展示了用 ember-try 让同一套测试跑在 LTS、发布版、beta 和 canary 上，又以社区项目举例说明怎样在 CI 里启动真实 Chrome。七年后，她署名的 React Compiler Beta 公告给已有应用一个更小的起点。团队允许先单独启用 linter，查出违反 React 规则的位置，再决定何时引入会改变产物的编译器。对应到 Codex，可以先让新检查只报告问题，在仓库承诺支持的实际环境中复核命中，再决定是否用它阻止合并。这是两次公开分享给出的迁移思路，具体门禁仍由项目决定。[EmberConf 本人讲稿，第 77–80 页](https://speakerdeck.com/poteto/emberconf-2017-confessions-of-an-ember-addon-author?slide=77) · [React Compiler Beta，独立使用 linter 一节](https://react.dev/blog/2024/10/21/react-compiler-beta-release#we-recommend-everyone-use-the-react-compiler-linter-today)

## 如何知道一种做法真的省了时间

同一公告记载了 Meta 在编译器上线前的研究。约 8% 的 React PR 使用手动记忆化。控制作者任职时长、改动长度和复杂度等因素后，这些 PR 的编写时间长 31%–46%。研究由 Vaishali Garg 牵头。文章把使用编译器后的效率提升列为预期，实际测得的是上线前两类 PR 的耗时差。评价 dot 时同样要保留比较对象。一次交接可以证明少了一次人工转发，要回答能省多少人的时间，还需在可比任务上记录人工操作和等待。[Lauren 署名公告，React Compiler at Meta 与脚注 2、3](https://react.dev/blog/2024/10/21/react-compiler-beta-release#react-compiler-at-meta)
