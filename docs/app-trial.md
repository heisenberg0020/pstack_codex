# 在两份 Electron 应用里试同一件事

在[对话清单](delivery.md#开发前后各试一次)里给出原版和修改版的启动入口、最短操作与待核对的现象。用户不用填表。自动检查只负责找差异，用户亲测后再决定哪些可以提 PR。

## 准备两个版本

需要 Python 3.12+、Git 和可信的 Electron 工程。自动检查另需 Node、Playwright、配套的 FFmpeg 和可用桌面。使用 `BENNY_PLAYWRIGHT_MODULE` 指向本机的 Playwright 包，或让 Node 直接解析 `playwright`。本次实测环境为 macOS。

Linux 只传递 `:99` 或 `:99.0` 这类本地 X 显示编号。请使用独立测试环境中的临时显示服务，如 Xvfb。工具不转交 `XAUTHORITY`、用户会话总线或 Wayland 会话。显示服务若依赖个人登录凭据，窗口可能无法启动。保留原有访问控制，改用专用测试环境。此处只验证了环境变量筛选，未在 Linux 实机启动窗口。

把下面的例子另存为 `desktop.json`，按应用调整入口、构建命令、数据目录变量及控件。将应用锁文件对应的依赖准备在检出根目录的 `node_modules`。若只需要独立的 Electron 二进制，可移除 `node_modules` 字段，准备时在 `PSTACK_ELECTRON` 指定可信可执行文件的绝对路径。

```json
{
  "entry": ".",
  "node_modules": true,
  "commands": [["node", "scripts/build.cjs"]],
  "profile_env": "DEMO_DATA_DIR",
  "steps": [
    {"op": "fill", "selector": "#quantity", "value": "12"},
    {"op": "click", "selector": "#apply"},
    {"op": "text", "selector": "#total", "value": "$84", "check": "total"}
  ],
  "explore": {"scope": "#catalog button", "limit": 6}
}
```

```sh
work=$(mktemp -d)
python3.12 -IB tools/app_trial.py prepare --repo "$repo" --base "$base" \
  --candidate "$candidate" --map desktop.json --out "$work/pair"
python3.12 -IB tools/app_trial.py check --trial "$work/pair" --out "$work/check"
```

- `base` 和 `candidate` 用完整 Git 提交号。也可以把 `--candidate "$candidate"` 换成 `--patch "$patch"`，例如使用[上游试合并](lead-fork.md)得到的补丁，基线须为当时的上游提交。两份副本都从已提交内容构建，不会包含当前工作区的临时修改。来源的依赖清单或锁文件不一致时不能共用预装依赖。
- 可选 `--fixture "$folder"` 提供同一组独立测试数据。默认从源码根目录解析 `entry`。加 `"fixture_entry": true` 时，入口相对测试数据目录，适合带自定义播种脚本的应用。脚本可通过 `process.cwd()` 定位当前源码。应用可读取 `PSTACK_FIXTURE`、`PSTACK_PROFILE` 和 `PSTACK_SIDE`。两边应使用相同数据，只用最后一个变量标注窗口。
- macOS 双击 `original.command`、`candidate.command` 试用，或运行 `python3.12 -IB tools/app_trial.py open --trial "$work/pair" --side original`。手动打开不录屏。启动前核对副本、清单与补丁摘要，每次复制到新的临时目录。退出后不保留临时收藏、登录或设置。

## 自动验证

`steps` 和 `explore` 可以单独使用，只有手动体验时可都省略。检查首个 Electron 窗口。最多 40 个指定动作，支持 `click`、`fill`、`press`、`visible`、`text`、`count`、`excludes`。用 CSS 选择器和可选的 `label` 文本子串筛选目标。`text` 对可见文字去掉首尾空格后精确比较。`excludes` 需要额外提供同一控件中表示内容已就绪的 `ready` 文字，防止列表尚未加载就通过。

`explore` 在指定区域每次点击后重新寻找可见按钮、标签页，最多 30 次，跳过表单和常见敏感操作。可加 `error_text` 监测异常文字。检查脚本异常、资源加载错误、弹出的错误消息及页面断言，保存两份 `desktop.json`、截图和 `video.webm`。有脚本和探索时，`before-exploration.png` 保留进入探索前的画面。发现结果只覆盖本轮实际操作，未检查系统菜单、原生文件框或其他应用。

## 入口变了，怎样验收同一种行为

假设原来从侧栏直接进入故事页，改版后要先点图录，再切页签。用 `navigate` 分别写两个版本的点击路径。下面的 `steps` 还能检查播放队列、播放进度和暂停状态。

```json
[
  {"op":"click", "selector":"#play"},
  {"op":"capture", "selector":"#queue", "name":"list"},
  {"op":"capture", "selector":"audio", "name":"before", "field":"currentTime"},
  {"op":"navigate", "original":["#story"], "candidate":["#catalog","#story"]},
  {"op":"visible", "selector":"#interview", "check":"interview"},
  {"op":"same", "selector":"#queue", "name":"list", "check":"queue"},
  {"op":"advanced", "selector":"audio", "name":"before", "check":"playing"},
  {"op":"click", "selector":"#pause"},
  {"op":"capture", "selector":"audio", "name":"stopped", "field":"currentTime"},
  {"op":"click", "selector":"#back"},
  {"op":"same", "selector":"audio", "name":"stopped", "check":"paused"}
]
```

每侧的导航路径都要有可点击的控件，展开后每侧仍限 40 步。显式导航允许入口变化，`explore` 保留原有的路径检查。

`capture` 在本侧内存里记下可见文字（默认 `text`）、控件的 `value` 或媒体元素的 `currentTime`、`paused`。捕获名不可重复。`same` 检查当前值与捕获值相等。`advanced` 检查数值没有倒退，翻页后再以 200 毫秒间隔采样至多 10 次，确认仍在增长。页面进度条更新慢时优先用媒体元素。没有读到有效值时，检查不会通过。

## 阅读结果

`prepare` 成功只表示两版已备好。运行 `check` 后查看 `report.json`。在 `visible`、`text`、`count`、`excludes`、`same` 和 `advanced` 断言上填写唯一的 `check`，即可在 `checks` 中逐项比较。场景编号和捕获名均用英文字母开头，后续可用字母、数字、点、短横线、下划线，最长 80 字符。

| 结果 | 原版 | 修改版 |
| --- | --- | --- |
| `fixed` | 失败 | 通过 |
| `preserved` | 通过 | 通过 |
| `regressed` | 通过 | 失败 |
| `unresolved` | 失败 | 失败 |
| `unverified` | 缺少完整对照或执行受阻 | 需复查 |

`findings` 分开列出候选新增、双方共有和原版独有的问题。例如队列已修复，但双方都缺字体，`checks.queue` 为 `fixed`，整体仍为 `failed`。没有编号时 `checks` 为空。原版经过的探索路径在候选版缺失时，需要重新确认覆盖。环境受阻返回 2，候选有异常返回 1，检查通过返回 0。未配置 Playwright 时，手动试用仍可用。

仅运行已审查的项目、构建命令和测试脚本。自动检查会核对 Electron 的用户数据与会话路径，手动启动依赖应用遵守隔离设置。临时目录和代理参数不能限制所有原生代码、联网、主进程或外部服务的副作用。需要严格隔离时使用专用环境。不得使用个人账号、真实媒体库、生产数据或密钥。

状态比较不会把捕获值写入断言结果。截图、录屏、控制台消息和提示仍可能包含页面内容，留在本地并使用合成数据。可用测试应用自己的离线会话和可见的登录态标记复测切页。实际平台登录与取流需要另行授权和验证。

`DESKTOP_QA=1 PSTACK_ELECTRON="$electron" python3.12 -IB -m unittest discover -s tests -p 'test_app_trial*.py' -v` 会启动本机测试窗口，检查动态控件探索、录屏、模拟会话和本地合成音频的播放状态。
