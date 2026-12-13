# 在固定提交验收可信工程

[project_qa.py](../tools/project_qa.py) 面向维护者已经审过的本地项目和命令清单。它会执行项目代码。禁止把 Issue、聊天里的片段、外部 PR、未审查的依赖或模型提交的 JSON 直接交给这个入口。它与 [Benny 的受限修复流程](benny.md) 分开。

## 从可复测的例子开始

在已提交示例的仓库根目录操作。需要 POSIX、Python 3.12+ 和 Git。浏览器部分另需普通 Node、已安装的 Playwright、对应 Chromium 与 FFmpeg。驱动从工具目录解析 `playwright`，也可设置 `BENNY_PLAYWRIGHT_MODULE` 指向审核过的绝对路径。构建用 PATH 上能加载该工程原生模块的 Node。历史解码通过的客户端内置 Node 在 macOS 上可能因签名限制无法加载 SWC 或 Rolldown。

```sh
work=$(mktemp -d)
python3.12 -IB tools/project_qa.py --repo . --commit "$(git rev-parse HEAD)" \
  --map examples/project-qa/sqlite.json --out "$work/qa"
PROJECT_QA_BROWSER=1 python3.12 -IB tests/test_project_qa.py -v
```

[笔记服务](../examples/project-qa/notes.py) 将数据保存在本轮临时 SQLite。先验证空笔记被拒绝，再用 API 写入 `api`，读取 20 次并检查响应。浏览器再填入 `browser` 并点击保存。页面须显示 `api, browser`，数据库须按顺序恰好有这两行。错误文本、超时、错误响应体、预算和数据库回归有独立反例。没有监听权限或不能嵌套 macOS 沙箱的宿主会跳过相关测试，检查实际跳过数。

## 复测 React 或 Next.js

[React 19 + Vite 8](../examples/project-qa/react) 和 [Next.js 16](../examples/project-qa/next) 两个计数器示例各自可作为独立 Git 项目根目录。取对应子目录内的文件放入独立的临时仓库并提交，在该检出根目录准备可信的本机依赖。包版本见各自的 package.json，仓库不包含依赖二进制和完整传递依赖锁。以 React 为例，`app` 指向已准备好的独立检出，换 Next.js 时同时切换检出和 JSON 文件。

```sh
python3.12 -IB tools/project_qa.py --repo "$app" --map examples/project-qa/react.json --out "$work/react"
```

## 替换为自己的工程

指定目标检出根目录 `--repo`、经过审查的 UTF-8 JSON 文件 `--map` 及不存在的路径 `--out`。`--commit` 可传本地完整的 40 位提交号，省略时固定开始时的 HEAD。源码按 Git archive 导出，遵循导出属性，拒绝源码链接，不包含未提交修改、子模块内容或 Git 元数据。

- [React + Vite](../examples/project-qa/react.json) 和 [Next.js](../examples/project-qa/next.json) 是两个可替换模板。两者都要求已装本地依赖、首页有 `#increment` 按钮及 `#count` 元素，点击一次应显示 1。Next.js 模板先试载本机对应的 SWC，再执行 webpack 生产构建。接入项目时按实际 DOM、路径、构建入口与响应改清单。
- `cwd` 是提交内的相对目录，默认仓库根。`node_modules: true` 会复制当前检出对应目录中预装的依赖，包括内部相对链接，拒绝指向副本外的链接。依赖不由提交号固定，须自行核对锁文件与依赖来源。Python 可在命令中直接使用可信虚拟环境解释器的绝对路径。
- `commands` 是按顺序执行的参数数组列表，可先运行单测再构建，例如 `[["npm","test"],["npm","run","build"]]`。不经过 shell。只有构建和测试时无需服务。`env` 接受字符串映射。参数与环境中的 `{python}`、`{host}`、`{port}`、`{db}` 分别替换为当前解释器、127.0.0.1、临时端口、临时数据库路径。应用获得 `HOST`、`HOSTNAME`、`PORT`、`QA_DB`，用测试凭据和虚构数据。
- `server.argv` 须启动前台进程并显式遵守回环地址和分配的端口。`server.ready` 指向无副作用且返回 200 的路径。命令、服务和浏览器驱动各用独立进程组，正常和异常退出时都会清理。不支持脱离进程组的守护进程。
- `http` 在服务就绪后按顺序执行。`path` 只接受本机相对路径，默认 GET、200。写操作可用 POST、PUT、PATCH、DELETE 并传 `json`，仅执行一次。`contains` 核对 UTF-8 子串。响应上限 4 MiB，不跟随重定向。GET 可用 `samples` 设 1 至 100 次。`p95_ms` 约束连接至读完响应的串行耗时，按向上取整的第 95 百分位判定。先核响应再判预算，保留全部耗时和最后一次响应摘要。
- `browser.path` 及 `steps` 指定一次 Chromium 操作。`fill`、`click`、`text` 使用 CSS 选择器，最后须断言可见文本，去首尾空白后精确比较。仅支持同源 HTTP。任何带 Location 的 3xx 响应都在第一跳中止，包括同源重定向，清单要直接填写最终路径。Playwright 也拦截跨源请求、服务工作线程和 WebSocket。`max_ms` 覆盖导航开始到断言完成，含取证环境的开销。浏览器和 HTTP 预算是本机回归检查，不可推断生产负载下的性能。
- `sqlite.query` 以只读方式执行一个 SELECT，最多 1000 行，按 `rows` 给出的顺序核对，建议显式排序。`timeout_s` 默认 120 秒，允许 1 至 1800 秒，分别限制每条命令、就绪、每组 HTTP 样本和浏览器执行，SQL 查询也有超时检查。

## 不预设路径的浏览器探索

已审查的本地测试服务可只给入口和预算。下例以应用根的 `app.py` 启动回环 HTTP 服务。把它另存成清单并沿用上面的 `--map` 调用方式。也可以在原有 `browser.steps` 旁增加 `explore`，此时先完成原脚本的末尾断言。

```json
{
  "server": {"argv": ["{python}", "app.py"], "ready": "/"},
  "browser": {
    "path": "/",
    "explore": {"limit": 8, "depth": 2, "buttons": true, "error_text": "加载失败"}
  }
}
```

- 从深度 0 开始广度优先探索同源可见链接，按路径和片段去重，跳过查询串、外站、下载、带凭据及常见敏感操作。`limit` 为 1–30 个访问动作，含首页和每次点击，`depth` 为 0–5。超出访问额度时 `truncated=true`，覆盖结论只适用于实际访问过的动作。
- `buttons` 默认关闭。启用后按原路径重新打开页面，核对按钮序号和文本再点击，每个动作至多一次点击。只选文字在 1–120 字符的非表单普通按钮，跳过禁用、提交、重置和常见中英文删除、付款、登出等操作。探索时只放行同源 GET/HEAD。过滤不能保证无副作用，尤其是操作型 GET 和共享的会话状态。只用独立测试数据和受信应用。
- 检查未捕获 JS 异常、控制台错误、HTTP 4xx/5xx、被拦请求、非空可见 `[role=alert]` 或 `[data-qa-error]`。`error_text` 可选，按可见正文子串匹配；使用提示性 alert 的项目需人工判断报告。`capture_text: true` 可选，每次访问记录正文前 1024 字符，默认关闭。
- `browser.json` 的 `visits` 记录路径、深度及按钮，`findings` 给出问题与对应 `finding-N.png`，`skipped_sensitive` 为敏感操作跳过次数。发现问题后继续剩余预算，再将本轮判为失败。截图、录屏、控制台和页面内容可能含敏感信息，按不可信数据保管。

`PROJECT_QA_BROWSER=1 python3.12 -IB tests/test_explore_release.py -v` 可在临时仓复测探索、修订、发布和恢复。`--artifact PATH` 供本地健康检查用，要求普通 tar 文件与固定提交的 Git 归档逐字节一致，实际运行来自待验制品。

## 判读与边界

标准输出是一行 JSON。新目录的 `report.json` 保留同样的结果，含提交、配置摘要、按顺序记录的检查、错误和证据文件 SHA-256。通过为 `passed`（0），断言、命令或预算失败为 `failed`（1），配置、环境或取证受阻为 `blocked`（2）。首个失败后停止。查看 `command-*.log`、`server.log` 和 `browser.json`。浏览器断言失败也会尝试保留 `screenshot.png` 和 `video.webm`。输出包含原清单、应用日志和可见内容，应保存在私有路径。

项目代码以当前用户身份运行，临时副本不能阻止项目访问宿主文件。报告的 `network` 字段区分平台、项目进程网络策略和浏览器策略。

- macOS 使用 `sandbox-exec` 限制构建、测试和服务进程的 IP 网络到回环地址，保留本地 Unix 套接字。此策略不覆盖 Playwright 驱动与浏览器。实测 Chromium 套用该策略会在创建页面时崩溃，未关闭 Chromium 自身的沙箱。
- Linux 使用宿主网络策略。请使用专用可信容器或隔离的 GitHub Ubuntu runner。工具不会自行切断外网，普通托管 runner 也可能允许外连。严格离线时须由宿主限制出站。仅运行可信的 Python 标准库合成项目时，省略 `browser` 和 `node_modules` 即可，无需 Node 或浏览器依赖。
- 浏览器模式在两个平台都只对页面请求实施 Playwright 路由限制，不能保证整个浏览器进程离线。只运行可信页面。要求全面断网时，另用限制出站且保留回环访问的受信环境。

工具默认关闭 Next.js 遥测、WASM 自动回退和锁文件自动修补，设置 npm 离线模式与不可用的回环 registry。框架或自定义脚本仍可能自行联网，应预先核实。流程不负责安装依赖、对接线上数据库或发送结果。
