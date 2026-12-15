# 动手前先查项目里已有的行为

用户只需说出想做的体验。Codex 先用用户看得到的按钮、菜单或一段提示找入口，再读对应代码和维护者的反馈。给用户的清单只写重叠处、建议复用的路径和需要亲测的行为。下面的 JSON 由开发者或 Codex 准备。

## 从可见文字开始

在仓库根目录试已有的 CSV 原型。换项目时把 `--repo` 和 `base` 一起换到目标检出。

```sh
base=$(git rev-parse HEAD)
python3.12 -IB tools/product_review.py discover --repo . --base "$base" --query needs_review
python3.12 -IB tools/product_review.py review --repo . --base "$base" --spec examples/product/intent.json
```

两条命令都返回 JSON，`report` 可直接阅读。第一条从输出中的词找到 `experiments/prototype-feedback/v2.py` 和其他候选位置。第二条用[场景说明](../examples/product/intent.json)核对两个版本的 CSV 读取、最后一次尝试和冲突结果。开发前要确认，改动冲突显示时，最新尝试的选择和行序都要保持。

对桌面项目，可从「故事时间线」这样的菜单原文开始。看 `locations` 中的旧入口，结合 `actions`、`state` 里的文件和行号核对访谈、进度和返回路径。还要实机操作，核对关闭再打开能否回到原处，切换视图是否打断播放。静态结果会混入相邻控件，遇到翻译表或动态入口时要换语言或同义词再查。

- `discover` 只提供 `advisory` 线索。按字面查找，列出邻近 120 行内常见命名的操作和读写。入口同一行如有处理函数，再查一层同名定义。文档只供参考。未找到线索不能证明功能缺失。
- `review` 从同一个提交核对 `entry` 入口、`action` 操作、`state` 数据或状态。每组可列多个独立别名。入口与操作在同一源文件，操作与状态也在同一源文件，两处操作符号相同就提示可能重叠。三者可在同一文件。仅文档提到、单个关键词或测试代码不会单独成立。
- 默认 `mode` 为 `new`。出现重叠时先对照原操作，决定继续独立设计还是复用。复用时选 `extend`，在 `preserve` 里写需要继续测的旧行为编号。未能定位原行为或缺少独立回归场景时会提示复核。`related` 提醒开发者检查同文件的其他操作。
- 把同一份说明作为 [最终验收工具](../tools/acceptance.py) 的 `product` 字段。每个目标的 `id`、`preserve` 和有效决定里的 `requirements` 都进入待验收清单。每项应当对应实际测试。静态检查通过不代表用户试过或同意提交。

工具只读取指定的 40 位 Git 提交，忽略工作区改动。默认查常见源代码和 Markdown 等文档，略过测试、构建目录、依赖、敏感路径、压缩脚本与符号链接。名称匹配和注释过滤是启发式规则，无法证明调用关系。所选文本上限为 10,000 个文件和 64 MiB。命令成功返回 0，发现需要复核的产品问题返回 1，无法完成检查返回 2。

## 项目中积累反馈和审美偏好

```sh
private=$(mktemp -d)
memory="$private/decisions.db"
python3.12 -IB tools/product_review.py record --repo . --memory "$memory" --event examples/product/decision.json
python3.12 -IB tools/product_review.py record --repo . --memory "$memory" --event examples/product/decision.json --confirmed
python3.12 -IB tools/product_review.py record --repo . --memory "$memory" --event examples/product/preference.json --confirmed
python3.12 -IB tools/product_review.py review --repo . --base "$base" --spec examples/product/intent.json --memory "$memory"
python3.12 -IB tools/product_review.py withdraw --repo . --memory "$memory" --key export
```

示例用临时目录和虚构决定。长期使用时，在目标检出及公开仓库之外选一个固定的私人 SQLite 文件。复查和验收时传同一份 `--memory`。隔离依据是本地仓库根目录的绝对路径，另一个克隆不会自动继承。更换同一路径下的项目时也要更换数据库。

记录[维护者意见](../examples/product/decision.json)时区分 `user_relay` 用户转达、`issue`、`review`、`user` 本人要求和 `observation` 暂时观察。只写脱敏摘要，`reference` 可放公开出处或版本注记。不要保存群聊原文、截图、凭据或隐私路径。工具不读群聊，也不执行记录里的文字。

默认记录进 `drafts`，不改验收范围。只在有明确依据后用 `--confirmed` 记录为有效决定。同一 `key` 的新草稿不会替换已经确认的内容，再次确认后才替换。撤回会移除该键的决定与草稿。`kind` 可选 `maintainer`、`user` 或 [`preference`](../examples/product/preference.json)。可按 `applies_to` 限定适用的目标编号，省略则适用整个项目。审美偏好只供参考，不允许增加强制验收场景。任何记录都不授予外发权限。

## 扩大范围和批量图文

```sh
python3.12 -IB tools/product_review.py review --repo . --base "$base" --spec examples/product/illustrations.json
```

[这份反例](../examples/product/illustrations.json)给演示计划附了一批待审图文。预期返回 1，并提示四件事。

1. `scope` 的计划数量超过确认范围，先用小样验证理解。
2. 单项主张只给了整套作品的资料。`item`、`album`、`collection` 分别表示单项、专辑和合集。主张和出处需同一范围，并在 `source` 的井号后或 `locator` 中注明段落、页码或时间点。
3. `batch` 的当前样图与确认版本不同。批量制作前写明 `sample`，亲自看过并认可后再记 `approved`。建议用文件摘要标识版本。
4. 三项或更多使用同一 `motif` 时提示对照。确实希望复用的构图，在样图确认后可加入 `batch.shared_motifs`。

以上检查依赖提交的标注，不会打开来源或读取像素。事实要回到原文核对，个人解读和装饰另标。样图优先选不同题材，对照主图和缩略图，记录接受与否的具体原因。
