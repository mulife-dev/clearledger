# Go 功能块定义（12 个生产块）

全部功能块均遵循 `magicBase` 解释器约束：`package block`、`func Handle(ctx, input, output) error`、无 `init()`、无全局变量、无 goroutine、禁止 emit `delete` 变更、每条 `update`/`adjust`/`action` 必带 `expectedVersion`、禁止在 `writeTargets[*].fields` 中直接写入 `version`/状态字段/审计字段/`computed`/`codeGenerator` 或动作托管字段、单批明细 `<= 15` 行、变更 `<= 64` 条、只读查询 `<= 16` 次、输出 `result <= 16 KiB`。

| 目录 | `scriptKey` | 核心职责与守卫 |
| --- | --- | --- |
| `sku-change-barcode/` | `skuItem.changeBarcode` | 直接脚本动作改条码：保留前导零、校验启用态与活跃条码唯一性 |
| `opening-commit/` | `openingStockBatch.commit` | 锁账校验、加权成本与期初流水、仓序 +1、零 AP（不变量 #6） |
| `purchase-confirm/` | `purchaseOrder.confirmOrder` | 锁账校验、`exact_sku` 入在途、仅已核价行计应付 |
| `purchase-price-patch/` | `purchaseLine.patchUnitPrice` | 策略 B：更新加权成本与当期成本差异流水，不动历史销售单 |
| `receipt-allocate/` | `receiptBatch.commitAllocation` | 直接脚本动作整批分款守恒（不含 `shortage`）、`closed` 守卫、`stockedApplied` 防重复、正品/残次分流 |
| `sales-preview-quote/` | `salesOrder.previewQuote` | 零售屏蔽批发价与进价、记忆价优先、优惠分摊除零守卫 |
| `sales-reserve-release/` | `salesOrder.reserveOrRelease` | 负库存双模式、草稿/挂单取消零库存、确认占货/取消释放、记忆价更新 |
| `shipment-dispatch/` | `shipment.dispatch` | 拆包/合包、防超发、实存与占用扣减、经 `operation: "action"` 级联调用销售单 `mark-partial-shipped`/`mark-shipped` 并同事务签发不可变 `printSnapshot` |
| `after-sales-inspect/` | `afterSalesOrder.inspectGoods` | 防超退、防超分摊净额退款、良品/残次分流、同价换货零现金、仅退款零库存（`goodsStatus` 由动作状态机托管） |
| `payment-settle-reverse/` | `paymentVoucher.settleOrReverse` | 绝不触碰库存、防重复退款、红冲生成反向负数行（零删除） |
| `inventory-matrix/` | `inventoryBalance.inspectMatrix` | 只读同款色码 11 维库存矩阵（`<= 16 KiB`） |
| `ledger-health-audit/` | `clearLedger.auditLedgerHealth` | 只读巡检负库存/待核进价/未结批次/待验售后 |
