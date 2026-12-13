# 参与 pstack_codex

如果遇到报错，请带上操作系统、运行命令、最小输入、期望结果和实际结果。发之前删掉密钥、账号、绝对路径、私人对话和无关日志。复现问题可以使用 [examples](examples/) 里的合成数据。

## 提交改动

1. 先查相近的 Issue 和 PR。新功能、外部服务或权限变更，先在讨论里说清使用场景。
2. 从最新的 `main` 建分支。修复问题时，先用同一输入复现，再增加一个原来就正常的对照。请勿顺手修改固定的 `vendor/pstack` 副本。
3. 按影响范围测试。PR 写清用户能看到什么变化、如何验证、哪里还没试。长日志和原始证据保留在本机。

## 本地检查

在仓库根目录执行。下面的回放和源码校验只用 Python 3.12 或更高版本。

```sh
python3.12 -IB tools/doctor.py --source-only
python3.12 -IB experiments/prototype-feedback/test_replay.py -v
python3.12 -IB -m unittest discover -s tests -p 'test_verify.py' -v
```

完整测试需要 Git、Node.js、相应的沙箱和可用的本地回环接口。请看清跳过了哪些用例。

```sh
python3.12 -IB -m unittest discover -s tests -v
```

已按[项目 QA](docs/project-qa.md)准备 Playwright、Chromium 和录屏组件后，可加上 `PROJECT_QA_BROWSER=1 LAB_BROWSER=1` 运行浏览器集成测试。测试采用合成项目和模拟的外部响应，无需提供个人令牌。请勿把实际模型调用、远端推送或发布操作加入默认测试。

更多细节见[交付说明](docs/delivery.md)和[项目约定](AGENTS.md)。
