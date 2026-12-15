# pstack_codex

<p align="center">
  <a href="https://github.com/cursor/plugins/blob/main/pstack/docs/guide/02-poteto-mode.md">
    <img src="vendor/pstack/docs/guide/images/router.jpg" width="600" alt="A dispatcher directs robots to the Bug Fix, Feature, and Investigation tracks under the /poteto-mode sign." />
  </a>
</p>

<p align="center">
  <strong>Use poteto’s pstack workflow in OpenAI Codex.</strong><br />
  <sub>Keep the failing input, the patch, and a test you can replay.</sub>
</p>

<p align="center">
  <a href="README.md">中文</a> · <a href="README_EN.md">English</a><br />
  <a href="vendor/pstack/"><img src="https://img.shields.io/badge/pstack-0.15.51-146c72.svg" alt="pstack 0.15.51" /></a>
  <a href="docs/delivery.md"><img src="https://img.shields.io/badge/Python-3.12%2B-326a94.svg" alt="Python 3.12+" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-397657.svg" alt="MIT" /></a>
</p>

<p align="center">
  <a href="#quick-start">Quick start</a> ·
  <a href="#choose-your-path">Choose your path</a> ·
  <a href="#use-with-codex">Use with Codex</a> ·
  <a href="#yorushika-player">Case study</a> ·
  <a href="#what-pass-means">What PASS means</a> ·
  <a href="#deep-dive">Deep dive</a>
</p>

> **New here?** Run the offline example below to see what a replay captures. To have Codex investigate a bug, skip to the [shopping cart example](#use-with-codex).

This independently maintained community project builds on [pstack](https://github.com/cursor/plugins/tree/main/pstack) by Lauren Tan ([@poteto](https://github.com/poteto)) and the bundled [Codex adapter 0.15.51](vendor/pstack/). Use it to split work across agents, investigate a bug report, compare two implementations, or follow up on failed checks and review comments in a pull request.

## Quick start

A CSV file tracks seven jobs. Two rows disagree about job E’s third attempt. One says it succeeded and the other says it failed. The original exporter aborts the entire batch. The fix keeps the other six results and marks E as `needs_review`.

Use macOS or Linux with Git and Python 3.12 or later. After cloning, you can run this example offline. It needs no Codex account, API key, or third-party Python packages. If your Python 3.12+ interpreter is called `python3`, substitute that for `python3.12` below.

```sh
git clone https://github.com/heisenberg0020/pstack_codex.git
cd pstack_codex

python3.12 -IB tools/doctor.py --source-only
work=$(mktemp -d)
python3.12 -IB tools/verify.py --out "$work/proof"
cat "$work/proof/v2-conflict.stdout"
```

Both checks should print `PASS`. The last command shows the seven results from the fixed exporter.

```csv
job,attempt,status
A,1,ok
B,2,ok
C,1,failed
D,1,ok
E,3,needs_review
F,1,ok
G,2,failed
```

In the same terminal, use the same Python version to rerun the checks from the saved files. If the reports match, `cmp` prints nothing and exits with status 0.

```sh
python3.12 -IB "$work/proof/tools/verify.py" --out "$work/replay"
cmp "$work/proof/report.json" "$work/replay/report.json"
```

To see why the original exporter stopped, open `$work/proof/v1-conflict.stderr`. The `$work/proof` directory contains the inputs, both versions of the code, and the output of each run. See the [original report and both implementations](experiments/prototype-feedback/).

## Choose your path

Most linked guides are in Chinese. The [upstream pstack guide](vendor/pstack/docs/guide/README.md) is in English.

| I want to | Start here | What to look for |
| --- | --- | --- |
| Find an existing feature | [Product review](docs/product-review.md) | Trace a visible label to existing behavior and record compatibility requirements |
| Verify the final commit | [Acceptance checks](docs/acceptance.md) | Compare two builds, follow a local branch, reject stale evidence and check the merged tree |
| Pick tasks at night and try the changes in the morning | [Chat checklist](docs/delivery.md#开发前后各试一次) | Reply with task numbers, then try each patch before approving a PR |
| Start a project with several services | [Local setup](docs/lab-stack.md) | Offline Python and Node dependencies, SQLite, test sessions and service checks |
| Try two Electron builds | [Desktop trials](docs/app-trial.md) | Separate launchers, screenshots, recordings and findings from the same steps |
| Contribute from a fork | [Fork follow-up](docs/lead-fork.md) | Related issues, upstream changes, a trial merge and review updates |
| Split a feature across agents | [Task coordination](docs/lead.md) · [Feature development](docs/feature.md) | Dependencies, saved progress, and a patch for review |
| Investigate a bug report | [Benny](docs/benny.md) · [Screenshots and follow-up](docs/feedback.md) | Output before and after the fix, a control case, and an independent review |
| Compare implementations | [Arena](docs/arena.md) · [Review panel](docs/arena.md#多候选工程评审) | Independent proposals, blind scoring, patch synthesis and replay |
| Test a website or service | [Project QA](docs/project-qa.md) · [Sandcastle](docs/sandcastle.md) | Browser recordings, health checks, and a local rollback rehearsal |
| Follow a PR within one repository | [PR follow-up](docs/pr-campaign.md) | CI failures, review comments, and fixes tied to specific commits |
| Check for recurring bugs | [Maintenance and project memory](docs/maintenance.md) · [Persistent service](docs/lead-service.md) | Related reports and results from rerunning past cases |

## Use with Codex

### Ask Codex to fix the shopping cart

Open this repository in Codex. [AGENTS.md](AGENTS.md) points to the bundled skills and instructions. The cart contains a deliberate bug. You need Node.js and a working process sandbox. Send this prompt to Codex.

> Ask Benny to investigate the shopping cart using `--map examples/feedback/node/project.json`. Each item costs `$7`. Entering `12` gives `$7` when it should give `$84`. Reproduce the bug before fixing it. Entering `4` should still give `$28`. Have another agent review the patch, then replay it against the original commit. Keep the patch and test results local. Do not push.

After the review passes, inspect `candidate.patch`, `before.json`, `after.json`, and `review.json` in the case directory. The original checkout stays unchanged. The [Benny guide](docs/benny.md) explains what happens if the bug cannot be reproduced, a fix already exists, or someone has claimed the issue.

### Use your own repository

1. Follow the [setup guide](codex-setup.md) to select the plugin, or ask Codex to read the bundled [Codex instructions](vendor/pstack/docs/harness/codex.md) and [poteto-mode](vendor/pstack/skills/poteto-mode/SKILL.md).
2. Specify the repository and commit, the files Codex may edit, and the commands that start and test your application. See the [project environment examples](docs/lab.md) and [Benny project configuration](docs/benny.md#换一个项目).
3. Give Codex one failing input and one input that already works. Ask it to run both in a temporary copy and confirm the working case still passes.

## Yorushika Player

[Yorushika Player #23](https://github.com/Asuka-deer715/yorushika-player/pull/23) puts the album guide and the existing story timeline behind one entry. Our first version added a second timeline. After talking with the maintainer, we moved song connections next to each song and kept the original interviews, journal and listening progress.

That experience shaped the [product and acceptance checks](docs/acceptance.md). In a post-merge replay, searching for the original menu label led us to the interview and progress code. The player’s targeted offline tests passed on both revisions, 9 on the base and 55 on the candidate. The merged tree matched the candidate. This replay used no streaming account.

The earlier [PR #19](https://github.com/Asuka-deer715/yorushika-player/pull/19) was closed. A replay with synthetic media confirmed that a video by another artist no longer appeared among matches. Both builds still had missing resources. Desktop reports now show both outcomes.

## What PASS means

- **Offline example.** The first `PASS` confirms that the bundled pstack source matches the pinned version. The second confirms that all six CSV cases behave as expected. The example runs two existing implementations without calling a model or opening a browser.
- **Full environment.** The full check also needs Node.js with Zstd support, Bun, and the `watch-pr` dependencies. Browser tests require Playwright, Chromium, and recording tools. Some tests use `sandbox-exec` on macOS or Bubblewrap on Linux. See [environment checks and delivery](docs/delivery.md).
- **Data and costs.** Inspect unfamiliar code and commands before running them. Keep private logs, keys, and screenshots outside the repository. [Arena](docs/arena.md) defaults to DeepSeek for both candidate B and the judge. Approve the data and budget before making external requests.
- **External actions.** Posting comments, pushing branches, merging, and publishing releases each require approval. To keep working after shutdown, you need another host or a cloud environment that stays online. See the [handoff experiment](experiments/offline-handoff.md) for what was tested.

## Deep dive

- [How poteto works](workflow.md) · [Early interviews](history-and-decisions.md) · [Workflow comparisons](author-experiments.md)
- [Replay a cart fix with two temporary commits](docs/cloud-replay.md) · [Community conventions](docs/delivery.md#了解目标社区的交流习惯) · [Contributing](CONTRIBUTING.md)

## Credits and license

Original code and documentation in this repository use the [MIT license](LICENSE). The bundled `vendor/pstack` comes from a [pinned commit of alainkaiser/plugins](https://github.com/alainkaiser/plugins/tree/c337366373ce1744070e307b72701c87dfe8317b/harness/pstack/codex) and retains [Lauren Tan’s MIT license](vendor/pstack/LICENSE). The header illustration comes from the [official pstack guide](https://github.com/cursor/plugins/blob/main/pstack/docs/guide/02-poteto-mode.md).
