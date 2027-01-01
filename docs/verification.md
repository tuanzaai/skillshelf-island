# 怎样验证公开版本

以下命令均从仓库根目录运行。基础环境为 macOS 13 或更高版本和 Python。推荐 Python 3.11+，使用 3.9 或 3.10 时需要 `tomli`。`PyYAML` 有助于解析复杂的文件头。先用临时样本验证，避免在日常技能目录里创建测试文件。

## 本机服务与合成数据

```sh
python3 -B -m unittest discover -q
python3 -B -m tests.lifecycle_scale --noise 100000
```

单元测试检查扫描、同一文件的多个入口、依赖、开关冲突、复核与恢复。规模测试会临时创建 1,000 份技能、107,992 行虚构索引和 24 份模拟报告，需要预留磁盘空间。想先做小样本检查可运行 `python3 -B -m tests.lifecycle_scale --skills 12 --rounds 1`。

读输出时确认重复入口合并、正文与资料轮次去重、同名副本互指，且索引和原报告未被改写。同名的两项可以有不同的下一步。只有一题的个人版优先提示复测，缺少报告的项目版提示对比同名。

## 浏览器与客户端

浏览器测试另需 Python Playwright 及其 Chromium。若尚未安装，可在专用虚拟环境内运行 `python3 -m pip install playwright` 和 `python3 -m playwright install chromium`。应用本身不依赖 Playwright。

```sh
python3 -B -m unittest -q tests.browser_demo tests.browser_lifecycle \
  tests.test_concurrent_review.ConcurrentReview.browser_windows
python3 -B -m unittest -v tests.client_smoke tests.evaluation_cli
```

- 浏览器用例覆盖预览与撤销、明暗主题、窄屏、维护清单、只读窗口和两窗口同时复核。
- 客户端用例使用隔离的配置目录和已安装的命令行客户端，验证列出的技能及撤销。Codex 协议测试使用本机回环模拟回答。缺少客户端可能跳过部分用例，请检查 `skipped` 数。
- 若想手工点一遍，运行 `python3 -B server.py --demo --port 0`，按[操作指南](guide.md)核对。再加 `--read-only` 重启，确认只能查看。

## Mac 应用与 WebKit

需要 Xcode Command Line Tools 和可用的图形会话。原生用例直接调用 `/usr/bin/python3`，请先检查它能使用 TOML 解析器。测试时会短暂出现演示面板。

```sh
bash macos/build.sh
codesign --verify --strict "dist/SkillShelf Island.app"
"dist/SkillShelf Island.app/Contents/MacOS/SkillShelf" --smoke-demo
swiftc -swift-version 5 -target "$(uname -m)-apple-macosx13.0" \
  -module-cache-path "$PWD/dist/ModuleCache" \
  macos/Island.swift tests/IslandSmoke.swift -o dist/IslandSmoke
dist/IslandSmoke
dist/IslandSmoke --eval-fixture
swift tests/EvaluationMaterials.swift
```

`--eval-fixture` 使用[模拟评测服务](../tests/evaluation_host.py)。它验证请求预览、复测、改写、冲突保护、备份和恢复。真实账号预检、本机库检查和真实作答均不在这组命令里。

## 本次源码核验范围

公开版使用虚构材料完成了 231 项单元测试、10 项浏览器用例和 4 项已安装客户端与回环用例，另通过上面的千项规模测试。原生构建、本机签名校验、演示面板和 WebKit 模拟选材与复测也已通过。测试数字对应本次源码快照，平台升级后请用自己的安装版本重新核对。

这些测试能验证程序如何处理证据。它们没有衡量某个私人技能的质量，也不能证明换一个模型后的效果、真实账号额度或不同电脑上的启动时间。
