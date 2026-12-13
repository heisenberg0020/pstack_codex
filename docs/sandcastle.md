# Sandcastle 发布前验收与本地预演

这项 Codex 适配把[发布交接实例](../workflow.md)中的候选版本、验收结果、贡献者异议和版本取舍分开。默认在本地生成候选源代码归档或回归报告。显式调用 `publish` 才可能创建 GitHub 标签和发布，正式版还要指定获准的版本号。它不会合并代码或主动发消息。哪些修复进入版本由负责人决定。

## 1. 先收齐当前版本的异议状态

负责人在可信私有目录保存一份独立的 UTF-8 JSON，三个字段都必填。下例中的 SHA 换为目标提交。`objections` 填仍未解决的异议，**只有已经核实没有异议时才能填空数组**。工具不读取 Slack，也不会从沉默推断同意。

```json
{
  "commit": "0123456789abcdef0123456789abcdef01234567",
  "version": "v1.2.3",
  "objections": ["导出测试仍有丢行，需要复核"]
}
```

`objections` 非空即 `paused`。缺文件、字段重复、提交或版本不符都将阻止验收。异议解除后由负责人更新同一份文件。只接受 `v主版本.次版本.修订版本`，遇到本地已有的同名标签停止。始终使用可信的 Git 检出、预装依赖、QA 清单及无外网的执行环境，具体权限与浏览器依赖见 [工程 QA](project-qa.md)。

## 2. 准备候选或派发回归

示例以当前仓库已经提交的笔记应用验收。把 `review` 换成负责人的文件。切换目标工程时同时替换 `--repo`、提交和 `--map`。

```sh
work=$(mktemp -d)
sha=$(git rev-parse HEAD)
review=/absolute/path/to/release-review.json
python3.12 -IB tools/sandcastle.py prepare --repo . --commit "$sha" \
  --version v1.2.3 --map examples/project-qa/sqlite.json \
  --review "$review" --out "$work/candidate"
```

`--out` 必须不存在。工具核对本地 HEAD、版本和异议，调用 [project_qa.py](../tools/project_qa.py) 验收固定提交。通过后导出 `source.tar`，重新检查异议与提交，然后写 `candidate.json`。这是 Git 归档，包含该提交的可导出源码，不含本轮临时构建目录或数据库。`digest` 为候选文件的 SHA-256，绑定目标、版本、异议文件位置、归档、配置和 QA 报告。报告含各检查的实际结果和日志、截图、录屏摘要。

需要只读核实合入的场景，可在 `prepare` 明确添加 `--repository OWNER/REPO --pr 38`。核对本地 origin 后，经已授权的 `gh api --method GET` 查询 PR 与 main，要求 PR 确已合入该仓 main，合入提交与远端 main 都等于目标提交。启用后，后续预演也会重复该只读查询。它不代替贡献者反馈文件。未传参时完全跳过 GitHub。

| 状态 | 退出码 | 交接 |
| --- | --- | --- |
| `ready_for_review` | 0 | 检查候选内容、实际 QA 结果、来源和打印的摘要。 |
| `regression` | 1 | 没有可发布候选。将 `report.txt` 和 `regression.json` 连同 `qa/` 交给获授权的修复者。 |
| `paused` | 2 | 有明确异议。先由负责人处理，禁止推进模拟发布。 |
| `blocked` | 2 | 核对版本、环境、提交、证据或远端状态。修正后用新目录准备。 |

`regression.json` 给出固定提交、失败步骤、证据路径与 `replay` 参数列表。复测时先核对工具和清单来源，只替换末尾的 `NEW_DIRECTORY` 为新目录。复现回归并验证修复后，针对新提交重新征询异议并验收。命令不自动调用外部模型、转发日志或修改目标项目。

### 修订后按旧故障重验

回归时目录内另生成 `inbox/regression-提交前缀.txt`，可交给现有 [Benny](benny.md) 的 `--inbox` 入口。反馈包含故障路径和截图位置，来自页面的文字一律作为数据。工具不会自行转发或创建 PR。

将 `original` 设为上次失败目录，`regression_sha256` 为原回执中的同名摘要。修复者在同一检出提交修订，负责人重新核对异议并更新 `review`，然后运行

```sh
python3.12 -IB tools/sandcastle.py prepare --repo . --commit "$(git rev-parse HEAD)" \
  --version v1.2.3 --map "$original/qa/map.json" --review "$review" \
  --retry-from "$original" --regression-sha256 "$regression_sha256" --out "$work/fixed"
```

要求原故障材料摘要一致、同仓同版本、修订提交严格后继、QA 清单逐字节相同。重验沿用 [浏览器探索](project-qa.md) 的入口和预算。之前失败的路径与按钮必须再次实际到达，隐藏入口也会阻止候选生成。修订又出现新回归时，下一轮使用最新的失败目录和摘要，保留先前的故障动作。若确需删除功能或调整验收标准，应另行评估并重新准备候选。

## 3. 确认具体摘要，只预演一次

```sh
python3.12 -IB tools/sandcastle.py simulate --out "$work/candidate" \
  --confirm "$approved_digest"
```

`approved_digest` 是负责人核对后明确选择的完整摘要，不能把上一条命令的输出直接管道送入。只使用自己准备的私有目录。命令核验批准值、QA 报告与证据，重新从固定提交导出归档比对，再查 HEAD、标签和当前异议。首次通过写入排他创建的 `simulation.json`，返回 `simulated`、`published=false` 和退出码 0。已有回执或并发重复请求返回 `already_attempted` 和退出码 2。去重范围为同一候选目录。中断后保留回执并先复核，不删除回执重试。不同机器或独立候选目录之间没有共享投递记录。

本地测试用 `python3.12 -IB tests/test_sandcastle.py -v`。覆盖未合入、远端 main 变化、本地 HEAD 变化、异议、重复版本、错误批准值、篡改、重复预演和回归复测。GitHub 响应来自本地替身。实际浏览器取证按工程 QA 说明运行。

## 4. 在独立本地目录演练预发布、正式切换及回滚

限未绑定 GitHub 的本地候选。下面的 `site` 首次必须是项目外的新目录，后续版本复用同一私有目录。检查 `candidate.json`、QA 证据和 `source.tar` 后指定 `approved_digest`。若使用上一步的修订结果，把 `candidate` 换成 `fixed`。

```sh
site="$work/channel"
python3.12 -IB tools/sandcastle.py stage --out "$work/candidate" \
  --site "$site" --confirm "$approved_digest"
```

`stage` 复查异议、HEAD 与制品，在独立版本目录保存源码包、健康检查清单和 `release.json`。默认重跑原 QA，亦可加 `--health PATH`，要求负责人先核对该清单中的所有命令。核实返回的 `release_sha256` 绑定候选、版本、源码、检查清单和上一版指针。以下命令只切换此本地目录的 `current.json`，整个过程 `published=false`。

```sh
python3.12 -IB tools/sandcastle.py promote --out "$work/candidate" \
  --site "$site" --confirm "$approved_digest" --release-sha256 "$release_sha256"
```

使用本地文件锁串行化操作。`promote` 复核两个摘要、异议和当前版本，通过原子重命名切换指针。实际解包所选制品执行健康检查，再复核制品和当前异议。成功返回 `promoted`。检查失败或中途出现异议时，校验并恢复旧指针，返回 `rolled_back`，退出码 1。初次切换失败时恢复为空。保留 `health/report.json`、`intent.json` 与 `result.json`，重复晋级已尝试过的版本会被阻止。若进程被强杀，先检查这些记录与当前指针，再按需恢复。上一版已损坏或磁盘写入失败时需要人工核对。

仅在确实要恢复时，使用 **当前版本** 的摘要，命令会再验证上一版的制品。无需仍然保有原工作副本或批准无异议。

```sh
python3.12 -IB tools/sandcastle.py rollback --site "$site" --release-sha256 "$release_sha256"
```

隔离验收使用 `PROJECT_QA_BROWSER=1 python3.12 -IB tests/test_explore_release.py -v`。本地正式切换只管理源码归档指针和健康检查，不管理生产服务、数据库迁移或 GitHub 正式发布。

## 5. 另行授权才能创建 GitHub 预发布或正式版本

下方命令默认预发布。明确获准正式发布时，还需在同一次调用中加 `--stable-version v1.2.3`，要求与已核准的候选版本逐字一致，发送 `prerelease=false` 并验证回执，成功返回 `release_created`。两种方式均保留 `make_latest=false`。一个候选目录只允许一次真实发布尝试，不能用该选项覆盖已有预发布。下面默认路径的其余校验同样适用于正式版本。

这一步会产生真实外部写入，可能触发仓库通知和 CI。只有获得指定仓库、版本和候选摘要的发布授权，且准备时绑定了对应的已合入非草稿 PR，才使用此入口。使用可信的 GitHub CLI 和只针对目标仓库的发布权限。`simulate` 不授予发布权限。

```sh
python3.12 -IB tools/sandcastle.py publish --out "$work/candidate" \
  --repository "$repository" --confirm "$approved_digest"
```

命令复核候选与证据、贡献者异议、origin、合入提交及本地 HEAD 和远端 main，分页检查没有同名发布，再核对远端标签不存在。先排他写入 `tag-intent.json`，仅通过新建 ref 将标签绑定到该提交。核实标签后复查异议、提交和发布状态，再独占写入 `release-intent.json`。创建预发布的 POST 紧邻前后，分别 GET 精确的 `git/ref/tags/版本`，要求引用名一致、类型为 commit 且 SHA 等于批准值。标签在请求前移动时不再发送创建预发布的请求。请求后移动或无法确认时进入 `needs_reconciliation`，不写成功回执，也不再次提交。设置 `draft=false`、`prerelease=true`、`make_latest=false`。仅发送版本、提交和源码归档摘要，不上传本地日志、截图或压缩包。

核对响应后返回 `prerelease_created` 和远端链接。出现异议、超时、写入结果不明或进程中断时，远端可能已有标签或发布。`paused`、`already_attempted` 或 `needs_reconciliation` 均要求停止，保留所有意图与回执并人工核对远端。禁止直接重试、删除意图或更换目录绕过。命令不覆盖已有标签，不回滚远端。GitHub 的多个请求不能形成一个原子事务，最后一次核查之后仍可能发生并发修改。此写入接口仅用隔离的本地 gh 替身测试，未在真实仓库执行。
