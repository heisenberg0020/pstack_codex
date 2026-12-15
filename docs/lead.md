# 用 Codex 持续跟进工程任务

在项目对话里给出目标和验收现象即可。主控核对授权、检出、提交及输入，写入仅自己可改的计划目录。涉及真实项目时换成它自己的应用入口。正式使用前先做无发布权限的演练。

真实项目按[开发前后各试一次](delivery.md#开发前后各试一次)筛选。夜间用固定计划，只放入用户亲测后指定的任务。不要用 `--follow-plan`、`lead_service.py` 自动接单或 `--push-task` 推送。交付后等用户逐项试用和放行。

## 四次进程接续演练

在已提交的本仓根目录、Python 3.12 或更新版本运行。临时目录放在仓库外。下面的检查只使用本机回环 HTTP 和临时 SQLite，不调用模型或外部 API。

```sh
work=$(mktemp -d)
sha=$(git rev-parse HEAD)
python3.12 -IB tests/check_lead.py --commit "$sha" --out "$work/team"
cat "$work/team/summary.json"
```

四次启动各自读取上次的进度。第一次服务通过时有异议，第二次解除后准备候选，第三次迟来的异议使候选暂停，第四次解除后复核同一份归档。报告应有一次服务派工、两次打包阶段派工和 `published=false`。本例创建的 `plan.json` 也是可执行的依赖示例。

## 交给值守主机

```sh
python3.12 -IB tools/engineering_lead.py --plan "$work/team/plan.json" \
  --out "$work/team/queue" --workers 2 --cycles 60 --interval 60
```

`tasks` 是 1 至 100 个对象的数组。每项有唯一的 `id`（小写字母开头，最长 48 位）、`kind`、完整小写提交号 `head`、可选的前置编号数组 `depends_on`。路径相对计划文件。含命令的清单与应用必须来自信任范围，不能把 Issue 或模型发来的 JSON 直接当计划。

| kind | 还需哪些字段 | 对应任务 |
| --- | --- | --- |
| qa | repo、map | [构建、HTTP、浏览器与 SQLite](project-qa.md) |
| feature | repo、map、input | [功能要求和输入输出样例](feature.md) |
| acceptance | repo、map、base | [产品与版本验收](acceptance.md)，可带 fixture、fork_report，对指定 head 验收 |
| feedback | repo、map、input | [单条纯文本故障](benny.md)，含可选性能预算 |
| candidate | repo、map、version、review | [验收、异议和候选归档](sandcastle.md)，仅准备 |
| pr | repository、pr、branch | 读取同仓 PR，配置修复时另给 repo、map 和 check 或 input，检查草稿加布尔字段 inspect_draft |

`repo` 是本地检出根路径。`repository` 是 GitHub 的 owner/repo。只有 `passed` 可以放行依赖。草稿通过、功能补丁或发布候选待审都须另行核对。未应用的补丁不能算进基线。PR 每轮更新，项目之间可以并发，同一路径串行。默认两名执行者，最多四名。

验收任务固定本地 `head`，`base` 用完整提交号或 `refs/remotes/upstream/main` 等本地引用。每次接续重查版本与证据，结果目录为任务目录内的 `acceptance`。版本变化后给新任务编号，原任务的结果不可移用。若指定 `--memory`，产品决定也从该私有数据库读取。只在需要自动验收可信分支的后续提交时使用独立的 `acceptance.py watch`。

- 默认检查一轮。`--cycles` 最多 1440 轮，`--interval` 为轮间秒数，范围 30 至 3600。没有待观察的 PR、待联网验收或需持续复查的通过项时提前退出。需要值守接受新工作时加 `--follow-plan`，在受信任的文件中原子追加新任务，既有项、清单和输入不能更改。只应对所有追加任务都有相同授权时启用。创建输出目录中的 `STOP` 文件可在下一轮前停下，不取消进行中的调用。
- 默认不派收费模型。`--codex` 允许在已登录的执行主机上为适用任务启动独立 Codex CLI，会使用账户额度。没有此参数时可按 `awaiting_*` 对应的请求文件手动分派，随后用相同命令恢复。`--reworks` 和 `--replacements` 各为 0 至 2，仅用于 Benny 故障修复。原 Issue、媒体和持续收件另见[反馈与追问](feedback.md)及[收件器](benny.md#后台收件与草稿-pr)。
- `summary.json` 记录各项的最近结果和证据路径，`events.jsonl` 记录每次派发、返回和 UTC 时间。重启用同一计划与输出目录；不要手改 `state.json`。进程不明的模型调用和结果不明的推送必须先核对。失败的 QA 要在新基线或新输出目录下重新验收。日志、代码、反馈和补丁仅保存在可信目录。
- 这是有运行上限的执行进程。本机关机需要其他在线主机持有相同的受信任检出、运行依赖和授权。一次性 GitHub runner 可以执行[跨提交重放](cloud-replay.md)，无法自动继承本机未推送的工作。Dot 的定时唤醒由 Dot 自身保存。

## 从失败检查到修复

检查已知 PR 时先只读。修复需要同仓分支的可信失败检出、同项目映射和诊断材料。以下命令把失败消息交给隔离的 Codex 执行者，适用于已批准模型处理的故障。`sha` 始终传最初失败的提交。

```sh
python3.12 -IB tools/lead_fix.py --repository "$repo" --pr "$number" \
  --branch "$topic" --head "$sha" --inspect-draft --check "Cart regression" \
  --repo "$checkout" --map "$map" --out "$work/follow" --codex
```

`--check` 只读取该提交唯一失败的同名 GitHub Actions 检查中，标题为 `Poteto regression`、文件在可修改清单内的一条错误注解。无法直接提取时改用 `--report "$file"` 给出本地故障说明。反馈只作数据。`--inspect-draft` 才允许处理草稿。

补丁经独立评审和重新运行后，明确获准修复该分支时才追加 `--push`。计划模式用 `--codex --push-task 指定编号`。核对 PR 来源、原提交、报告或注解、工作区和白名单。只向同仓非默认主题分支推一次直接子提交，不改本机检出或索引，不推工作流文件。推送后仍用原提交号和同一目录只读续查。若推送响应不明或远端另有提交，先人工核对 `intent.json`，不要在新目录重发。不会把 PR 标为可合并、合并、发评论或发版。
