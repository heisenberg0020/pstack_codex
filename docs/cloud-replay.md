# 在临时副本复核一对修复提交

在私有、一次性的 POSIX runner 上使用受信任的复核脚本和 [购物车验收清单](../examples/project-qa/cart-replay.json)。先审查两个提交中要执行的代码。只给检出步骤仓库读取权限，关闭凭据持久化。执行测试时不要提供账号、令牌或其他秘密。复核程序使用独立临时目录和最小环境，无法隔离任意恶意代码或阻止测试主动联网。

## 重放购物车回归

准备 Python 3.12 或更新版本、Git 和 Node。在仓库根目录运行下面的例子。它会把[购物车](../examples/feedback/node/)复制到临时目录，在那里创建失败和修复两个提交。购物车原来只读取数量的第一位，第二次提交让它读取完整数字。原检出和远端都不会改变。

```sh
work=$(mktemp -d)
checkout="$work/checkout"
git init -q "$checkout"
git -C "$checkout" config user.name Fixture
git -C "$checkout" config user.email fixture@example.invalid
mkdir -p "$checkout/examples/feedback/node"
cp examples/feedback/node/*.cjs "$checkout/examples/feedback/node/"
git -C "$checkout" add examples/feedback/node
git -C "$checkout" -c commit.gpgsign=false commit -qm "Reproduce a wrong cart total"
before=$(git -C "$checkout" rev-parse HEAD)
sed 's/Number(quantity\[0\])/Number(quantity)/' examples/feedback/node/cart.cjs \
  > "$checkout/examples/feedback/node/cart.cjs"
git -C "$checkout" -c commit.gpgsign=false commit -qam "Read the full quantity"
after=$(git -C "$checkout" rev-parse HEAD)
python3.12 -IB tools/cloud_replay.py \
  --repo "$checkout" \
  --before "$before" --after "$after" \
  --map examples/project-qa/cart-replay.json \
  --out "$work/replay"
```

`--out` 须是检出目录外的新目录。GitHub Actions 中可放在 `$RUNNER_TEMP`。不要直接把测试日志写入工作流命令流。只将 `report.json` 保存在有访问限制的制品中。

## 核对证据

退出码 0 和 `status=passed` 表示以下检查均通过。

1. 修复版的唯一直接父提交是失败版。两者的文件路径、可执行位保持一致。Git 差异只改清单内的普通文件。
2. 从两个提交分别执行 `git archive`。逐文件核对 Git 对象摘要和可执行位。在失败版临时目录运行原测试与回归用例。
3. 把真实 Git 差异应用到失败版临时目录。核对整棵树和独立导出的修复提交一致，再分别跑两组测试。每次执行都核查文件未被测试改变。

| `checks` | 原测试 `control` | 回归用例 `regression` |
| --- | --- | --- |
| `before` | 退出 0 | 退出 1，报告输入 12 得到 $7，应得 $84 |
| `patched` | 退出 0 | 退出 0，检查数量 2、12、101、1234 |
| `after` | 退出 0 | 独立副本同样通过 |

`report.json` 保存提交号、树 ID、清单与补丁摘要、修改路径、整树核对结果和各检查的退出码、标准输出与错误流。失败会返回非零，已创建的输出目录中保留失败原因和已有观测。

## 替换验收清单

`editable` 只列出获准修改的相对文件路径。`control` 和 `regression` 分别为原测试、回归用例的参数数组。第一项用 `node` 或 `python3`，第二项为提交中的只读测试脚本。允许附加参数。每次执行限 30 秒，每路输出限 256 KiB。把失败时的完整一行诊断填入 `expected_failure`。整棵树只支持普通文件和目录。符号链接、子模块及改变归档内容的导出规则会被拒绝。

离线运行 `python3.12 -IB tests/test_cloud_replay.py -v`。测试在临时仓库中构造提交对象，覆盖父子关系、越界修改、错误症状、控制用例失败和输出目录保护。
