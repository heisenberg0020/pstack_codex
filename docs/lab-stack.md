# 在陌生仓库启动多个服务

用 `tools/lab_stack.py` 检查本地 Git 仓库。只给 `--repo` 和 `--out` 时，扫描当前提交，生成建议清单，不安装依赖、不执行项目代码。清单按服务入口命名，识别读取 `PORT` 的 Python `http.server` 和 Node HTTP 服务，通过 `API_URL` 等变量推断服务依赖。其他框架可以手动指定同样使用端口环境变量的 Python 或 Node 脚本。需要 Python 3.12 以上，运行服务需要 macOS 的 `sandbox-exec`。

```sh
work=$(mktemp -d)
python3.12 -IB tools/lab_stack.py --repo "$repo" --out "$work/scan"
cat "$work/scan/plan.json"
```

检查 `report.json` 中的锁文件和 SQL 路径。Codex 根据项目补齐 `plan.json`，保留自动填入的完整提交号。下例让前端调用后端，再用合成账号验证后端登录和数据库状态。根据项目删除不需要的检查。

```json
{
  "commit": "替换为扫描生成的提交号",
  "services": {
    "web": {"entry": "web.cjs", "ready": "/", "depends_on": ["api"]},
    "api": {"entry": "api.py", "ready": "/"}
  },
  "http": [{"service": "web", "path": "/", "contains": "total=44"}],
  "login": {"service": "api", "path": "/login", "protected": "/private", "contains": "signed in"},
  "sqlite": {"seed": "seed.sql", "query": "SELECT items FROM cart", "rows": [[7]]},
  "timeout_s": 30
}
```

只对可信提交和已核对的计划使用 `--map`。临时副本来自 Git 归档，忽略未提交修改。不要在项目中放真实密码、生产数据库和个人资料。运行时只用临时目录、随机回环端口和本轮生成的账号。项目代码不能直接访问外网。安装阶段使用可信的本机 npm 和 pip，禁用安装脚本和下载，安装进程的文件访问权限与服务沙箱不同。

```sh
python3.12 -IB tools/lab_stack.py --repo "$repo" --map "$work/scan/plan.json" \
  --out "$work/original"
```

- **Python** 自动找入口到根目录最近的 `requirements.lock` 或 `requirements.txt`，用 `--wheels` 指向本机可信 wheel 目录。所有依赖含传递依赖都须写成 `包名==版本 --hash=sha256:摘要`。各 Python 服务共用同一份锁文件和临时 venv，需要本机 pip 支持 `--python`。
- **Node** 自动找最近的 `package-lock.json`，支持 v2/v3 的 SHA-512 固定包。可用仓内相对路径 `file:*.tgz`，或用 `--npm-cache` 指向已有的 npm 缓存。每个锁文件只运行一次 `npm ci --offline --ignore-scripts`。缺包、哈希不符或需要安装脚本时检查项目的依赖条件。当前不处理 workspace 链接、Docker 编排和原生模块构建。
- **服务** 按依赖顺序在仓库根目录执行。服务读取 `HOST`、`PORT`、`QA_DB` 和声明的上游地址，例如依赖 `api` 的服务会拿到 `API_URL`。各服务的 `ready` 须返回 200。可用 `http` 对指定路径做 GET 和正文检查。最多 12 个服务，每步默认超时 30 秒。
- **测试登录** 指定服务读取 `QA_USER` 和随机的 `QA_PASSWORD`。工具依次检查匿名请求被拒、JSON 登录返回 Cookie、带 Cookie 的请求得到预期正文、新的匿名请求仍被拒。登录字段为 `username` 和 `password`，匿名拒绝码默认 401，可设 `denied` 为 403。按 Cookie 路径和过期时间选择凭据。只测试本地 HTTP 会话，不登录第三方平台。凭据和 Cookie 不写入报告。
- **SQLite** 启动前在临时库执行仓内建表和初始化脚本，结束前核对 SELECT 结果。无论通过或失败，都会关闭进程组并清理副本、临时数据库和日志。

验证[工程环境](lab.md)产物时，在同一命令中改用新的 `--out`，加 `--input 原始需求.json --lab 候选目录`。程序先离线重放候选，在独立副本中应用核对过的补丁，再按同一份清单验收。比较两份报告的 `commit`、`map_sha256`、`dependencies` 和 `status`，只有 `failed` 变为 `passed` 且输入一致才说明该场景得到修复。仅服务就绪是 `ready_only`，环境或材料缺失是 `blocked`。

运行 `python3.12 -IB tests/test_lab_stack.py -v` 可重放离线集成场景，包括双服务、登录和 SQLite、坏依赖、退出清理及单服务补丁的前后对照。
