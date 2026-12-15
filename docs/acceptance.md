# 从产品需求验到最后一次提交

一个典型问题是把侧栏入口挪到页签以后，老用户还能不能读访谈、找回自己的笔记，以及继续播放。先找原行为，再给它们各取一个可测的名字。开发、回归和提交前复查共用一份清单。用户只需要看到怎么试和哪些行为有变化。

## 跑通一个例子

在可信的仓库根目录使用 [CSV 示例](../examples/product/acceptance.json)。这里用同一提交做对照，预期三项都是 `preserved`。测试读取两个干净快照，未提交的改动不会进入结果。

```sh
base=$(git rev-parse HEAD)
work=$(mktemp -d)
spec=examples/product/acceptance.json
python3.12 -IB tools/acceptance.py plan --repo . --base "$base" --map "$spec"
python3.12 -IB tools/acceptance.py run --repo . --base "$base" --map "$spec" --out "$work/proof"
python3.12 -IB tools/acceptance.py status --repo . --base "$base" --map "$spec" --out "$work/proof"
```

换项目时把 `--repo` 指向目标检出，`--base` 指向原版的完整提交号或本地 Git 引用，`--head` 默认 HEAD。开发前先用 [discover](product-review.md) 从界面文字找代码。在 `product.goals` 填入口、操作和状态线索，已有行为用 `mode: extend`，在 `preserve` 写必须保持的验收项。具体配置由 Codex 或开发者准备。

- `plan` 只读基线，不启动应用。三类线索串起来、拟新增重复功能时会提醒复核。对已有功能声明扩展时，需找到原行为及独立回归场景。范围变化、图文来源和样图确认见[产品检查](product-review.md)。`missing` 列出还没有检查的场景。结果 `planned` 只说明已安排对应的验证。
- `--memory` 指向项目外的本地 SQLite。确认过的维护者决定可增补验收项。个人审美偏好只作参考。运行和复查都传同一路径。仅记录用户提供且适合保留的简要决定，不收集对话原文。
- `run` 先在临时 Git 对象库试合并。冲突时查看本轮目录的 `comparison.json`，有上游更改还没合入时先同步。原版和候选直接用两个提交准备，无需中转大补丁。两个版本均执行声明的检查。新功能只存在于候选时，可在 `candidate_only` 列出对应的命令编号，旧行为不能列入。
- `status` 重查基线、候选、配置顺序、关联记忆、受验依赖、验证工具和本轮文件摘要。变更或损坏返回 `stale`，新结果需再执行 `run`。审核的对象是提交，另用 `git status` 检查有无漏掉的工作区修改。合并后固定原基线与验收过的候选，再传 `--merged 完整合并提交号` 比对文件树。匹配只说明文件一致。

## 测试如何接入

`checks` 把场景编号对应到命令参数数组。可选 `build` 是两侧各执行一次的构建命令列表。每条命令默认上限 120 秒，可用 `timeout_s` 调整。要复制预装的依赖时用 `node_modules: true`，两版依赖清单和锁文件须与本机检出相同。每侧拥有独立的临时目录，同一侧命令按配置顺序共享构建结果。使用稳定的断言，不要让本次检查修改下次检查的输入。命令约定 0 为通过、1 为断言失败、其他为未验证。若测试框架把环境故障也报为 1，需检查日志，或用受信任的适配脚本分开状态。未核实断言、跳过项和覆盖范围前不能宣称问题已解决。

Electron 应用把[桌面配置](app-trial.md)放在同一份 JSON 的 `desktop` 下。给需要验收的断言加 `check` 场景编号。可另给 `--fixture` 指向隔离测试素材。不同界面可用 `navigate` 各走自己的入口，用 `capture`、`same` 和 `advanced` 核对状态。两版的手动启动入口在本轮 `pair` 里，录屏和明细在 `desktop`。只有构建、点击或探索时，不能替代需求对应的断言。

| 场景结果 | 含义 |
| --- | --- |
| `fixed` / `preserved` | 原版断言失败后候选通过 / 两边通过 |
| `regressed` / `unresolved` | 候选新增失败 / 两边断言都失败 |
| `unverified` | 执行环境或检查证据不完整 |
| `candidate_passed` / `candidate_failed` | 只在候选测过，无法推断原版表现 |

桌面报告另列双方都有、原版独有和候选独有的异常。目标修好仍可能有其他错误。总状态会保留这些错误。第一次执行前审查命令、两个提交和测试素材。只运行可信代码。临时目录和 macOS 网络限制不能替代系统隔离。日志、窗口录屏和本地记忆保留在仓外。

## 跟进上游和后续提交

固定队列任务 `kind: acceptance` 接受 `repo`、`head`、`base`、`map` 以及可选 `fixture`、`fork_report`。见[队列](lead.md)。已固定的任务检测到换版即停止沿用结果。若要自动复测连续的本地提交，显式指定受信任的本地分支，确保只有可信的开发者能往这个分支写代码。例如在另一份项目检出运行以下命令。

```sh
python3.12 -IB tools/acceptance.py watch --repo "$repo" --base refs/remotes/upstream/main \
  --head refs/heads/topic --map "$spec" --out "$work/proof" --cycles 10 --interval 60
```

每轮比较本机引用，有变化则重验。分支非快进或测试定义改动后停止。最多 1440 轮，每轮间隔 30 至 3600 秒。创建输出目录内的 `STOP` 可让下一轮停止。此命令不自动 fetch、推送、改写冲突或启动云任务。

要自动查看远端，在[独立的 Fork 跟踪](lead-fork.md)中使用 `--rounds`。验收时可加 `--fork-report "$follow/latest.json"`。远端报告中的基线、候选和试合并树必须与本地一致，否则标为 `fork_moved` 或旧证据已失效。仅给静态文件时不能证明远端仍然最新。提交前刷新跟踪，检查时间、评审、CI 和本地结果。遇到 `action_required` 保持等待，不改代码。

## 联网与人工确认

声明 `"online": ["resume"]` 时，本地检查通过后等待联网验收。使用者在单独授权的环境里试同一个版本，核对行为后只给出本轮 `proof` 和已声明项目的结果。不要把账号目录或平台凭据交给工具。

```json
{"proof":"替换为本轮输出的 proof","results":{"resume":"passed"}}
```

```sh
python3.12 -IB tools/acceptance.py attest --repo "$repo" --base "$base" --map "$spec" \
  --out "$work/proof" --online "$work/online.json"
```

保持与运行时相同的其余参数。结果只接受 `passed`、`failed`、`blocked`。工具只核对版本绑定和清单，无法证明填报内容真实。摘要用于发现变更，不能防止有目录写权限的人重写整份证据。联网回执单列为 `attested`，不得称为自动测试。自动通过不代表用户亲测或同意外发，`approved` 始终为假。
