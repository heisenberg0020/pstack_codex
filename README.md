# pstack_codex

[English](README_EN.md) · [MIT](LICENSE) · [上游许可](vendor/pstack/LICENSE)

<img src="vendor/pstack/docs/guide/images/router.jpg" alt="pstack" width="560">

为 Codex 提供项目检查、双版本测试和提交验收的社区工具集。基于 Lauren Tan 的 [pstack](https://github.com/cursor/plugins/tree/main/pstack)。

### 离线示例

```sh
python3.12 -IB tools/doctor.py --source-only
python3.12 -IB tools/verify.py --out "$(mktemp -d)/proof"
python3.12 -IB tools/acceptance.py --help
```

[产品检查](tools/product_review.py) · [验收样例](examples/product/acceptance.json) · [桌面试用](tools/app_trial.py) · [上游跟踪](tools/lead_fork.py)

### 原版插件

完整 Git 克隆可在仓库外导出 [pstack 0.15.51](https://github.com/alainkaiser/plugins/tree/c337366373ce1744070e307b72701c87dfe8317b/harness/pstack/codex)。默认检出仅保留运行文件与测试素材。

```sh
python3.12 -IB tools/doctor.py --export-plugin ../pstack-0.15.51
```
