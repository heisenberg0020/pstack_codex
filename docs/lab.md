# 从陌生工程到可复验补丁

这两个入口只用于受信任的独立本地 Git 工程。先提交应用与测试，输出目录放在工程外。只读取指定提交的常规文本文件，临时副本随运行结束清理。工具不推送、不合并、不发布，原检出不变。

## 不联网跑通一个新工程

需要 Python 3.12+、Git。CLI 运行依赖 macOS 的 sandbox-exec 或 Linux 的 /usr/bin/bwrap。浏览器验收当前需要 macOS、预装 Node、Playwright、Chromium 及录屏组件，依赖路径与 [project QA](project-qa.md) 一致。缺少隔离环境时会停止。

在工具仓根目录执行以下命令。示例只为一次性副本初始化 Git。要试 Python，可把第一行的 node 换成 python。

```sh
lang=node
tmp="$(mktemp -d)"
cp -R "examples/lab/$lang" "$tmp/app"
git -C "$tmp/app" init -q
git -C "$tmp/app" add .
git -C "$tmp/app" -c user.name=demo -c user.email=demo@example.org -c commit.gpgsign=false commit -qm fixture
spec="examples/lab/$lang.json"
python3.12 -IB tools/engineering_lab.py --repo "$tmp/app" --input "$spec" \
  --out "$tmp/lab" --scripted "examples/lab/$lang-actions.json"
python3.12 -IB tools/engineering_lab.py --repo "$tmp/app" --input "$spec" --replay "$tmp/lab"
python3.12 -IB tools/lab_bootstrap.py --repo "$tmp/app" --out "$tmp/web" \
  --input "$spec" --lab "$tmp/lab" --expect 'Sum 15'
```

Node 示例需要替换已有模块并创建解析模块。Python 示例修复计算函数。两者的 CLI 和网页共用逻辑，点击 Compute 后，修复前分别显示 Sum NaN 和 Sum 12，修复后显示 Sum 15。可核对 `lab/candidate.patch`、`lab/round-*/result.json` 以及 `web/before` 和 `web/after` 各自的 browser.json、screenshot.png、video.webm。

## 无配置探测网页

另一个可复测的工程是 [快递计费](../examples/parcel/request.json)。复制 `examples/parcel/*.py` 到空目录，按上例创建独立提交。CLI 运行和开发采用 `examples/parcel/request.json`，只提供清单中的四个源文件和用例。对待审补丁执行 `--replay` 后，在本机用 `lab_bootstrap.py`，带上相同的 `--repo`、`--input`、开发回执目录 `--lab`、新的 `--out` 和 `--expect 'Parcel total USD 12'`。它会单独发现 server.py，点击 Calculate 应从 0 变为 12。开发者负责核实模型获准的数据和费用，仓库不含任何密钥。

```sh
python3.12 -IB tools/lab_bootstrap.py --repo "$app" --out "$new_result" --expect '处理成功'
```

识别使用 PORT 的唯一 Python http.server 或 Node http 入口，要求绑定 127.0.0.1，首页为 /。扫描导入和依赖声明，从已提交文本构建只读临时副本。Python 使用无 pip、无用户包的临时 venv，Node 使用独立模块目录。每次只允许绑定所分配的回环端口。浏览器从页面发现链接和按钮，跳过表单、提交、重置和常见危险操作，只允许同源 GET/HEAD，最多探索 8 个状态、深度 2。控件文字无法证明操作无害，限无生产数据、无外部副作用的应用。

要求按钮点击前页面没有预期文本，操作后可见正文前 1024 字符出现该文本。省略 `--expect` 只验证文字变化。带 `--lab` 时先离线重放开发步骤，再校验补丁和变更后文件哈希，分别在新环境运行原版和候选版。看 report.json 的 `transition` 判断是否从失败转为通过。已有浏览器错误、服务无法启动、依赖缺失会中断验证。更复杂的登录、输入、上传、长链路或自定义启动过程仍需专用计划。

## CLI 开发和模型权限

请求以 [Python 示例](../examples/lab/python.json) 和 [Node 示例](../examples/lab/node.json) 为准。离线探测只需 task 与 examples，每例给出 stdin 和完整 expected_stdout，保留换行。单独使用 `--repo --input --out` 会探测入口并跑基线。默认按 package.json 的 bin/main 或 cli、main、app、index、src、__main__.py 等常见布局发现 CLI。支持独立测试脚本、Python unittest、无参数的顶层同步 test_ 函数、Node 脚本和可选独立构建脚本。可用 entry、tests、build 明确文件路径。生成的构建文件不会在不同命令之间保留。任意 npm 生命周期、原生扩展和需要联网安装的工程不在范围内。

如果 package.json 的 scripts.test 含 shell 串联、Mocha 等非直接 Node 入口，且没有手填 tests，工具只会自动选择已准许的 smoke.js、test_*.js、*.test.js、*.spec.js 等标准命名文件中导入 Node 内置 assert 或 test 的独立测试，也支持 .mjs 和 .cjs。未找到则停止。报告中的 `test_scope=independent_only`、`selected_tests` 和 `skipped_scripts` 明确列出覆盖范围。这个结果不能说明原 npm 测试套件通过。手填 tests 会按指定清单执行，也不运行 npm 生命周期。构建脚本仍需单独确认。

| 模式 | 如何使用 |
| --- | --- |
| 离线脚本 | `--scripted FILE` 指定 JSON 动作数组。每轮可 list、search、read、build、test、probe、edit_and_test、stop，或调用已配置的 terminal 和 browser 检查。 |
| Codex | `--codex --max-calls N` 使用禁用 shell、插件和联网搜索的临时 Codex 执行器。 |
| DeepSeek | `--live --max-calls N` 调用 Arena 候选 B 的官方 API，使用同一工具集。仅在明确授权外发与费用后执行。每轮一次，最多 8 轮，每次上限 4096 输出 token，失败不自动重试。 |
| 离线重放 | 用 `--replay 原输出目录` 替换输出目录和模型参数，重新执行同一提交、请求、依赖与动作，不调用模型。 |

模型调用必须显式给出 files、editable。仅允许修改已读取的可编辑源码，新增文件需列入 create。测试、构建和其他文件只读。模型可看到任务、样例、获准的路径、检索结果、所读源码以及截断后的运行诊断。不得放入密钥、私人材料或会在输出中泄露它们的依赖。常见敏感路径及内容过滤不能识别所有秘密。资料上限为 512 个 UTF-8 文件，单文件 1 MiB，总计 8 MiB，单次读取窗口总计 100000 字节。每条 CLI 命令在新沙箱内运行，限时 10 秒。

可选 packages 是由 path 和 sha256 组成的数组。path 必须为本机已审核归档的绝对路径。支持简单纯 Python 的 -none-any.whl 模块和 npm 的 package/ 布局 .tgz 文本包。按摘要校验后解包，不运行安装钩子，不自动推算传递依赖。

## 可选的终端和浏览器检查

在 `--input` 文件中显式列出 `files` 和 `editable`。每类可配置 1 到 4 个检查，入口必须是 `files` 中不可编辑的同语言脚本。模型或离线脚本只能按名称选择，例如 `{"action":"browser","query":"compute"}`。命令参数、网址和操作步骤均由本地配置控制。

沿用上面的 Node 示例，在已具备浏览器依赖的 macOS 上运行。以下命令在临时目录中扩展请求，保留原示例文件。

```sh
python3.12 -IB - "$tmp/checks.json" <<'PY'
import json, sys
from pathlib import Path
spec = json.loads(Path("examples/lab/node.json").read_text())
spec["files"].append("server.cjs")
spec["terminal"] = {"single": {"argv": ["tests/check.cjs"]}}
spec["browser"] = {"compute": {"entry": "server.cjs", "steps": [
    {"op": "click", "selector": "button"},
    {"op": "text", "selector": "button", "value": "Sum 15"}
]}}
Path(sys.argv[1]).write_text(json.dumps(spec))
PY
python3.12 -IB tools/engineering_lab.py --repo "$tmp/app" --input "$tmp/checks.json" \
  --out "$tmp/checked" --scripted examples/lab/node-actions.json
python3.12 -IB tools/engineering_lab.py --repo "$tmp/app" --input "$tmp/checks.json" \
  --replay "$tmp/checked"
```

- `terminal` 直接执行指定脚本，`argv` 含脚本名最多 12 项。默认仅反馈退出码。启用 `"diagnostic": true` 后，最多返回标准错误或标准输出末尾 400 个字符，疑似敏感输出标为 `withheld`。完整命令结果留在本地 `command.json`。
- `browser` 从回环地址的 `/` 开始，允许 2 到 8 步。选择器限简单的 `#id`、`button` 或 `output`，至少一次 `click` 或 `fill`，最后用 `text` 验证可见文字。截图、录屏和浏览器日志留在本地。

基线和每次编辑后，只要 CLI 构建、选定测试和指定示例通过，就会自动执行所有已配置检查。候选补丁在独立副本重建且全部通过才返回 `ready_for_review`。仍需独立审核、检查测试覆盖与泛化。重放返回 `replay_passed`。测试命令如下。

```sh
LAB_BROWSER=1 python3.12 -IB -m unittest discover -s tests -p 'test_*lab*.py' -v
```
