# 第一次用 dot 复核这个仓库

如果你的账号可以使用 [ChatGPT Dots](https://chatgpt.com/dots) 和 Codex Cloud，先确认云环境能读取你选择的仓库。在云环境里核对仓库名和分支，复制一个完整提交号。首次试用只需要读取代码。没有云环境也可以直接做 [README 里的本地回放](README.md#快速开始)。

在同一个 dot 对话里发出请求。把下面的 `<提交号>` 换成你复制的值。

> 在关联的 Codex Cloud 环境里检出 pstack_codex 的 `<提交号>`，核对 HEAD，按 AGENTS.md 运行 README 里的本地回放。告诉我任务 E 为什么需要复核、它有没有影响其余任务，以及你实际执行了什么命令。只读仓库，输出放在临时目录，不要推送。

打开 dot 的 **Activity**，在任务卡中核对提交号、运行结果和失败信息。若出现访问请求，确认目标仓库和所需权限，再决定是否批准。后续意见可以在原对话里补充，例如「请另一位执行者只读原始 CSV，独立算一次最终成功率，再比较结果」。

[历史试验](experiments/offline-handoff.md#2026-11-28-在线对照)记录了电脑在线时的两次派工。它没有验证关机后仍能持续接单。[dot 任务说明](https://learn.chatgpt.com/docs/dots/tasks-and-memory)
