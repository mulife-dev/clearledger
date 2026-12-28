# 页面与数据契约（59 页 / 73 数据源）

- 协议：`magic.application-ui/v1`，采用多文件目录布局 `application/pages/index.json`（子目录 `pages/`、`data-sources/`、`entity-views/`），由 `tools/official_pack_and_verify.sh` 调用官方 `magicRunner` `modelpackage.Build` / `Parse` / `ParseUnpacked`、`applicationpagecapability.Inspect` 与 `ValidatePageActionRuntimeMaterial` 完成校验与确定性打包（`artifactDigest` 纳入 4 个 `assets/` 资源，与 `modelDigest` 区分）。
- `navigationMode: "tree"`（7 组主导航：运营总览、组织与策略、商品与价目、往来方档案、库存与期初、采购与分款、销售售后与资金），全部 31 项实体均具备页面组件与 `entityViews`，全部 33 项具名实体动作均已挂载到对应页面组件。
- `entity-views/*.json` 严格对齐 `magicRunner` 规范：`entry.kind: "support"`；全部 `datetime` 字段映射为 `type: "string"`、`format: "date-time"`、`widget: "datetime"`；`required` 严格对应约束 `req`；全部外键关系补齐 `relations` 声明且 `sortable: false`；只读视图 `form: {}`。
- 包含 1920×1080 深色大屏（`screen`）、概览页（含 `instance-todos` 待办中心、`record-audit-log` 审计时间线及 `toolbarActions: ["audit-ledger-health"]`）、采购/销售表格与看板（`table-and-kanban` 配对 `entity-table` + `grouped-board`，并配套同条件 `status` 筛选数据源 `R-purchaseOrder-board`/`G-po-board`、`R-salesOrder-board`/`G-sales-board`）、9 个主从详情页（`summary-and-tabs` + `related-records` 配齐 `createPage`/`createPrefill`）、11 个双模创建/编辑表单与 15 个新建表单（严禁包含服务端注入字段如 `codeGenerator.bindField`、`computed.targetField`）。
- 金额字段在表格/表单/详情均以 `scale: 100, precision: 2, unit: "元"` 定标展示，底层保持 `int64` 分存储；概览 `metric-group` 聚合求和卡片因平台当前未开放聚合指标 `scale`，明确标注 `(分)` / `分`。
- `distribution-chart` 统一使用 `groupBy`/`value`；`grouped-board` 不携带 `createPage`/`detailPage`/`editorPage`；全部 `list`/`options` 数据源均以 `id asc` 结尾并满足 `maxPageSize <= 100`、`filters <= 12`、`groupBy <= 4`（不含非标准键 `maxGroups`）。
