# ClearLedger 权威模型定义目录

- 应用标识：`clearledger`（UUID：`e10e8d692c20550a834df580a78f641f`，`pkgPrefix`：`clearLedger`）
- 版本：`0.1.0-dev.1` / `modelRevision: 1`
- 规模：31 实体 / 483 字段 / 33 实体动作 / 1 应用动作 / 12 Go 功能块 / 30 页面 / 59 数据源
- 页面布局：多文件目录 `application/pages/index.json`（`pages/`、`data-sources/`、`entity-views/`）
- 本目录由 `tools/generate_model.py` 确定性生成（`blocks/*/*.go` 与 `blocks/*/definition.json` 为手写生产源码）。
