# 在 Poteto 项目里使用 Arena

在 Codex 里说「用 Arena 比较几个方案」，附上目标、可以发给 DeepSeek 的材料和本次调用预算。主控准备同一份题目和 3 至 6 项判据，负责派工、独立评分、整合与复测。若题目涉及私有代码，先确定允许发出的最小片段，无法确认时只在本地整理。

| 角色 | 本仓默认值 | 能看到的内容 |
| --- | --- | --- |
| 主控 | 当前 GPT 会话 | 用户目标、候选、裁判意见和本地实测 |
| A | Codex 原生子代理 `gpt-6.2-sol@high` | 全新上下文，读取 A 的题目 |
| B | DeepSeek 官方 `deepseek-v4-pro` | 普通模式仅收到题目。工程模式按清单读取文件和运行反馈 |
| 跨厂商裁判 | DeepSeek 官方 `deepseek-v4-pro` | 独立请求，收到题目、判据和随机标为 X、Y 的两份正文 |

裁判与主控来自不同厂商，裁判与 B 使用同一模型。匿名化隐藏分配关系，无法消除风格偏好或正文里的自我标识。发送前检查两份正文。普通模式只交付文本，由主控检查和验证。工程模式由本地受限程序执行修改和测试。两种模式均不共享聊天历史，不改全局 Provider、其他项目或云端 dot。

双候选保留上述默认设置。要让更多模型在同一提交上竞争，使用[多候选工程评审](#多候选工程评审)。

## 凭据

工具先找环境变量 `DEEPSEEK_API_KEY`，未设置才读取 `~/.config/poteto/deepseek-api-key`。文件只放一行密钥，由当前用户持有，权限设为 600。不要粘贴到聊天、命令参数或仓库。macOS 默认 zsh 可用以下命令首次保存。

```zsh
(
  umask 077
  mkdir -p ~/.config/poteto || exit 1
  read -rs 'key?粘贴 DeepSeek API Key 后回车：'
  echo
  [[ -n "$key" ]] && print -r -- "$key" > ~/.config/poteto/deepseek-api-key
)
```

## 主控执行顺序

以下命令在仓库根目录运行。Python 3.12 或更高版本即可。`status` 只检查本地来源和格式。`prepare` 使用新的私有目录，固定题目和评分标准，两个步骤都不联网。

```sh
python3.12 -IB tools/arena.py status
run="$(mktemp -d)/run"
python3.12 -IB tools/arena.py prepare --brief examples/arena/gap.json --out "$run"
```

1. 参照[示例](../examples/arena/gap.json)填写 `task` 和 `rubric`。主控从 `plan.json` 读取角色并核对可用性。原生派工时使用 `fork_turns="none"`，把 A 的模型与推理强度拆开传入。只给 A 指向 `a/task.txt`，要求独立完成且不署名，写到 `a/answer.txt`。记录实际子任务标识与模型，配置文件本身不能证明 A 已运行。
2. 同时运行下方第一条命令。B 只收到 `b/task.txt`。等待两份答案，检查是否含敏感信息或作者名。完成检查后才运行第二条命令。每条命令各发一次[按量计费的官方请求](https://api-docs.deepseek.com/quick_start/pricing)，输出上限各 2048 token，包括推理消耗。本次授权用完后不能自行重试。

```sh
python3.12 -IB tools/arena.py candidate --run "$run"
python3.12 -IB tools/arena.py judge --run "$run"
```

3. 主控先按判据独立评分，再查看 `judge/answer.txt` 和本地的 `judge/mapping.json`。B 和裁判各有独立的 `receipt.json`，包含响应标识、实际模型、用量和摘要。失败时保留 `request.json` 防止重复计费。如有缺席、截断或评审未按判据完成，报告缺口。
4. 比对主控评分和裁判意见。对代码先审查，再在隔离环境运行两份原始交付和同一组回归输入。记录实际差异、选择理由、借用的部分和复测结果。可复现的失败优先于主控或裁判评分。

## 工程候选 B

`tools/arena_engineer.py` 支持 Benny 的 Python、Node 命令行项目和静态 Web 应用。操作起点是当前工作目录所在 Git 仓的 HEAD。先检查[文件清单](../examples/feedback/node/project.json)、[题目与输入](../examples/arena/cart.json)和基线输出，确认它们都允许发给 DeepSeek。正式运行会按模型请求发送指定源码、测试以及截取的标准输出和错误。不能让模型选命令、访问清单之外的文件、改测试、推送或提交。只允许调用受信任清单中指定的入口，不能安装依赖或操作登录中的浏览器。

```sh
work=$(mktemp -d)
map=examples/feedback/node/project.json
brief=examples/arena/cart.json
python3.12 -IB tools/arena_engineer.py --map "$map" --brief "$brief" --out "$work/baseline"
```

默认仅运行隔离基线。获得数据和费用许可后才运行以下第一条命令。`--max-calls` 取 1 至 6，单次最多输出 4096 token。每轮先登记请求，网络失败时停止。模型先选文件，再交精确替换。程序在隔离副本上重跑两次症状、正常对照和原测试，失败时允许模型根据实测反馈继续修改。独立的 `--replay` 只用本地提交和证据，检查补丁、文件清单及修改前后的实际结果。

```sh
python3.12 -IB tools/arena_engineer.py --map "$map" --brief "$brief" --out "$work/engineer" --live --max-calls 6
python3.12 -IB tools/arena_engineer.py --map "$map" --brief "$brief" --replay "$work/engineer"
```

加入双候选时，先用 `arena.py prepare` 创建同题的 Arena，两个题目的 `task` 必须逐字相同。让 A 在同一提交独立提交统一差异格式的补丁。在重放命令后加 `--arena-run "$run"`，成功后写入空的 B 席，保留实际 API 回执和补丁各自的摘要。跳过普通 `candidate` 命令。主控检查两份差异、复测相同输入，另有授权才执行 `judge`，它会把题目、判据和两份补丁发给裁判。

2026 年 12 月 13 日，V4 Pro 在自造购物车用例上用了两次请求。数量为 12 的价格从 $7 修为 $84，数量为 2 的对照仍为 $14。GPT 与 V4 Pro 独立生成的补丁字节相同，两份候选都通过原测试和 9 组输入。本次未另调裁判。保留故障样例便于复测。

### 用真实浏览器离线演练

先按 [Benny 的说明](benny.md)准备本机 Playwright、Chromium 和 FFmpeg。以下命令使用[静态订单页](../examples/feedback/web/project.json)、[故障步骤](../examples/arena/web.json)和[固定动作](../examples/arena/web-actions.json)，无需 API 密钥。

```sh
work=$(mktemp -d)
map=examples/feedback/web/project.json
brief=examples/arena/web.json
python3.12 -IB tools/arena_engineer.py --map "$map" --brief "$brief" --out "$work/web" --scripted examples/arena/web-actions.json
python3.12 -IB tools/arena_engineer.py --map "$map" --brief "$brief" --replay "$work/web"
```

`--scripted` 和 `--live` 互斥。固定动作与真实请求使用同一套权限、测试和补丁检查，结果标明 `mode=scripted` 和 `calls=0`，不能填入 Arena 的 B 席。正式 Web 请求沿用上一节的 `--live` 命令，改用 Web 的清单、题目和新输出目录。

在 `$work/web` 下检查 `before.json`、`after.json`、`candidate.patch` 和 `before.media`、`after.media`。两个媒体目录各含一次症状操作的 `screenshot.png`、`video.webm`。重放会校验原媒体的格式与 SHA-256，再重新操作页面比较观察文本、对照和测试。它不覆盖旧媒体，也不要求视频逐帧相同。

在提交 `1bba908` 的网页上，固定动作演练和离线重放均通过。12 本的总价从 $7 变为 $84，2 本和 4 本仍为 $14、$28。此处只验证工程执行器，模型没有参与演练。

### 限制候选能读、能运行的内容

- 清单逐个列出允许外发的 Git 路径。最多 512 个普通 UTF-8 文本文件，单个最多 1 MiB，合计最多 8 MiB。忽略工作区改动。禁止链接、通配符、同名路径和清单外查找。清单、题目文件各不超过 128 KiB。
- `search` 在当前副本中做字面量搜索，最多返回 20 条带行号的摘录。`read` 一次最多读 8 个文件，`read_lines` 每次读一个文件的连续 1 至 400 行。行号从 1 开始，两端都计入。已选文本合计超过 100000 字节时会清除先前选择。一个请求仍超限就改用更小的范围。
- `edit_and_test` 每次最多做 8 处唯一的精确替换，只接受刚才展示的 `editable` 文本。`support` 含测试和构建脚本，始终只读。补丁上限为 16000 字节、150 个差异行。通过后自动结束。
- 可在清单中增加 `"build": ["tools/check.py"]`。选择 `support` 中独立的 Python 或 Node 脚本，不附参数。它在 Benny 沙箱中读取隔离副本，只能在临时目录写入。每次构建和测试使用新环境，后续命令不会继承构建产物。基线构建或测试失败时不请求模型。候选构建失败时跳过本轮后续检查，保留改动，下一轮接收失败输出。每轮详情见 `round-*/test.json`。
- `probe_web` 用全新离线 Chromium 在当前副本上执行 1 至 12 步 `fill` 或 `click`，目标限于元素 ID。只返回清单 `observe` 指定的文字，不能修改固定复测步骤。浏览器不连接远程资源，不读取现有用户配置。截图和录屏仅保存在本机。
- 每次搜索、阅读、探查和修改都占一轮。正式请求只发送题目、去除 `repository` 的清单、选中源码、搜索摘录和运行反馈。每条标准输出与错误流最多发送前 2000 个字符。检查清单时也要确认测试与错误输出允许外发。

## 两份工程补丁用同一基线复测

当 A 的 `answer.txt` 与已导入的 B 都是针对同一提交的统一差异补丁时，主控先运行以下本地检查。`--extra` 可重复给出最多八个同题的额外用例。每份用例沿用工程题结构，变更故障输入和预期。额外用例也可以是原本就正常的行为。

```sh
python3.12 -IB tools/arena_match.py --run "$run" \
  --map examples/feedback/web/project.json --brief examples/arena/web.json \
  --out "$work/compare"
```

`match.json` 给出每个用例的症状、对照、原测试以及两份补丁的摘要。`eligible` 只列出全部检查通过的候选。主控还需核查改动范围和非样例行为。在本次外发许可内，才可另用 `judge` 请求匿名评审。

## 多候选工程评审

[arena_panel.py](../tools/arena_panel.py) 接收 2 至 8 个工程候选、主控和 1 至 3 个外部裁判。主控与外部裁判须来自不同厂商。它在本机准备任务、运行补丁、汇总独立评分并复测融合结果。由主控把题目交给各席位，再把答卷放回对应目录。程序不发送模型请求，不读取密钥，不修改检出。席位配置是声明，主控须另核实际模型、独立会话和发送授权。

在目标仓库根目录执行。下例的第三席是另一个独立的 GPT 会话，想换厂商时用实际获准的 `厂商/模型` 标识替换即可。

```sh
work=$(mktemp -d)
run="$work/panel"
cat > "$work/roles.json" <<'JSON'
{
  "controller": "openai/current",
  "candidates": ["openai/gpt-6.2-sol", "deepseek/deepseek-v4-pro", "openai/gpt-6.2-sol"],
  "judges": ["deepseek/deepseek-v4-pro"],
  "rubric": ["读取完整数量", "保留原先单个数字的行为", "改动范围小且易读"]
}
JSON
python3.12 -IB tools/arena_panel.py prepare --run "$run" --panel "$work/roles.json" \
  --map examples/feedback/node/project.json --brief examples/arena/cart.json
```

1. `prepare` 可再带最多 8 份 `--extra` 隐藏样例，格式与 `--brief` 相同，题目相同且输入互异。按配置顺序把各自的 `candidate-1/request.json`、`candidate-2/request.json` 等和获准的基线材料分别交给候选。只接收对固定提交的统一 diff，UTF-8、LF 换行，放入各自的 `answer.patch`。不要交出整个批次目录。
2. 执行 `python3.12 -IB tools/arena_panel.py review --run "$run"`。无答卷的席位记为缺席，空白、CRLF 或非 UTF-8 答卷只淘汰对应席位。各补丁在同一基线上独立检查改动范围、构建、复现、对照、原测试及隐藏样例。通过不足两份就停止。`checks/match.json` 保存判定、答卷摘要及每份用例、原始输出和媒体的 SHA-256。评审后若答卷或复测证据变动，`finish` 会拒绝沿用旧评分。
3. `judge-0` 是主控，`judge-1` 起按配置顺序分配。各自只读本席的 `request.json`，不要看对方评分、席位目录或 `mapping.json`。材料使用随机代号和原版行号，不能消除代码风格或自我标识带来的偏好。每份 `response.json` 都要包含本席的 `request_id` 和全部入选代号。按判据顺序各给 0 至 2 分，并写明理由。可在 `grafts` 推荐其他候选的独立片段，使用评审材料里的实际编号。以下为两份入选的格式示例。

```json
{
  "request_id": "从本席请求复制",
  "ratings": {
    "X1": {"scores": [2, 2, 2], "reason": "只改取值位置，保留调用接口"},
    "X2": {"scores": [2, 2, 1], "reason": "完整读取数量，但改了无关显示逻辑"}
  },
  "grafts": {}
}
```

运行 `python3.12 -IB tools/arena_panel.py finish --run "$run" --out "$work/result"`。每位评审单独加总分数。所有人选出同一个唯一最高分时，自动采用它为基础，移植所有评审一致推荐的片段。重叠改动会报 `conflict`，并列或分歧会报 `needs_decision`。主控核对 `decision.json` 中的各方理由后，可在新输出目录重跑 `finish`，加 `--pick "$work/pick.json"` 指定取舍。使用当前评审的摘要，避免旧决定误用于另一批代码。

```json
{"review_sha256":"复制 decision.json 对应值","base":"X1","reason":"保留原接口","grafts":{"X2.3":"单独移植输入归一化"}}
```

每次融合都从原始提交重建，重新运行全部样例。只有 `ready_for_review` 才导出 `candidate.patch`。回归时看 `replay/match.json`。程序按行合并，无法自动化解同一段代码的不同写法。需要手写新实现时让它作为新提案再测。复测通过后按[对话清单](delivery.md#开发前后各试一次)交给用户亲测。

运行 `python3.12 -IB tests/test_arena_panel.py -v` 可用固定答卷重演真实 Node 购物车、隐藏题淘汰和自动融合。评分分歧、冲突、回归阻断和证据变化使用离线测试替身。

## 本次合成题的观察

2026 年 12 月 13 日用示例实测，B 和裁判均返回独立的 V4 Pro 响应。两份函数都能找出缺失值。B 的第二条断言把不含 1 的输入预期成 4，直接运行失败。裁判给两份答案各 6 分，未发现错误。主控选取可直接运行的 A。这个样例验证了跨厂商交接，也说明裁判的静态阅读可能漏错。单题无法比较两个模型的整体能力。
