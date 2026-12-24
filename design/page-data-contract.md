# 页面与数据契约（29 页 / 42 数据源）

- 协议：`magic.application-ui/v1`，`navigationMode: "tree"`（7 组主导航：运营总览、组织与策略、商品与价目、往来方档案、库存与期初、采购与分款、销售售后与资金）。
- 包含 1920×1080 深色大屏（`screen`）、概览页（含 `instance-todos` 待办中心、`record-audit-log` 审计时间线及 `toolbarActions: ["audit-ledger-health"]`）、采购/销售看板（`grouped-board`）、主从详情页（`summary-and-tabs` + `related-records`）。
- 全部金额字段在列表/表单/详情均以 `scale: 100, precision: 2, unit: "元"` 定标展示，底层保持 `int64` 分存储。
- 全部 `list`/`options` 数据源均以 `id asc` 结尾并满足 `maxPageSize <= 100`、`filters <= 12`、`groupBy <= 4`。
