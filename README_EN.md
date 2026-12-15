# pstack_codex

[中文](README.md) · [MIT](LICENSE) · [Upstream license](vendor/pstack/LICENSE)

<img src="vendor/pstack/docs/guide/images/router.jpg" alt="pstack" width="560">

Community tools for product review, two-version trials and commit verification in Codex. Based on Lauren Tan’s [pstack](https://github.com/cursor/plugins/tree/main/pstack).

### Offline example

```sh
python3.12 -IB tools/doctor.py --source-only
python3.12 -IB tools/verify.py --out "$(mktemp -d)/proof"
python3.12 -IB tools/acceptance.py --help
```

[Product review](tools/product_review.py) · [Acceptance example](examples/product/acceptance.json) · [Desktop trials](tools/app_trial.py) · [Upstream changes](tools/lead_fork.py)

### Original plugin

A full Git clone can export [pstack 0.15.51](https://github.com/alainkaiser/plugins/tree/c337366373ce1744070e307b72701c87dfe8317b/harness/pstack/codex) outside this checkout. The default checkout contains the runtime and fixtures.

```sh
python3.12 -IB tools/doctor.py --export-plugin ../pstack-0.15.51
```
