# Go 功能块定义（12 个生产块）

全部功能块均遵循 `magicBase` 解释器约束：`package block`、`func Handle(ctx, input, output) error`、无 `init()`、无全局变量、无 goroutine、禁止 emit `delete` 变更、每条 `update`/`adjust`/`action` 必带 `expectedVersion`、禁止在 `writeTargets[*].fields` 中直接写入 `version`/状态字段/审计字段/`computed`/`codeGenerator` 或动作托管字段。全部 `FilterEntityValue` 调用均已升级为 `MP-02` 条件化查询（`params`/`in`/`pagination`），全部业务拒绝均通过 `failBusiness` 写入 `output["error"]` 返回结构化 `ActionBusinessError`（`businessCode`/`message`/`details`）。`batch` 档单批明细上限提升至 `<= 50` 行（`timeoutMs <= 3000`、只读查询 `<= 32` 次、单页 `<= 200` 条、变更 `<= 200` 条），`default` 档维持 `timeoutMs <= 1000`、查询 `<= 16` 次、单页 `<= 100` 条、变更 `<= 64` 条，输出 `result <= 16 KiB`。

> 边界说明：`receipt-allocate` 若单批 50 行全部为不同新 SKU 的 `good_stocked`，或 `sales-reserve-release`/`shipment-dispatch` 单批 50 行跨 50 个不同 SKU/订单，可能触及平台 `maxMutations: 200` 硬上限并被事务原子拦截；常规同单多码批处理安全处于限额内。

| 目录 | `scriptKey` | 预算档 | 核心职责与守卫 |
| --- | --- | --- | --- |
| `sku-change-barcode/` | `skuItem.changeBarcode` | `default` | 直接脚本动作改条码：保留前导零、按 `barcode` 精确查重、校验启用态与唯一性 |
| `opening-commit/` | `openingStockBatch.commit` | `batch` | 锁账校验、按仓与 SKU 过滤库存、加权成本与期初流水、仓序 +1、零 AP（不变量 #6） |
| `purchase-confirm/` | `purchaseOrder.confirmOrder` | `batch` | 锁账校验、`exact_sku` 入在途、仅已核价行计应付 |
| `purchase-price-patch/` | `purchaseLine.patchUnitPrice` | `default` | 策略 B：精确查账期与默认货位余额、更新加权成本与当期成本差异流水，不动历史销售单 |
| `receipt-allocate/` | `receiptBatch.commitAllocation` | `batch` | 直接脚本动作整批分款守恒（不含 `shortage`）、`closed` 守卫、`stockedApplied` 防重复、正品/残次分流 |
| `sales-preview-quote/` | `salesOrder.previewQuote` | `batch` | 零售屏蔽批发价与进价、记忆价优先、门店价目覆盖全局价目、优惠分摊除零守卫 |
| `sales-reserve-release/` | `salesOrder.reserveOrRelease` | `batch` | 负库存双模式、草稿/挂单取消零库存、确认占货/取消释放、记忆价更新 |
| `shipment-dispatch/` | `shipment.dispatch` | `batch` | 拆包/合包、回查涉单全部兄弟销售行保证 `allDone` 准确、防超发、经 `operation: "action"` 级联销售状态并签发不可变 `printSnapshot` |
| `after-sales-inspect/` | `afterSalesOrder.inspectGoods` | `batch` | 防超退、防超分摊净额退款、良品/残次分流、同价换货零现金、仅退款零库存（`goodsStatus` 由动作状态机托管） |
| `payment-settle-reverse/` | `paymentVoucher.settleOrReverse` | `batch` | 按核销明细 `id IN` 精查关联单据、绝不触碰库存、防重复退款、红冲生成反向负数行（零删除） |
| `inventory-matrix/` | `inventoryBalance.inspectMatrix` | `default` | 只读同款色码 11 维库存矩阵（`<= 16 KiB`） |
| `ledger-health-audit/` | `clearLedger.auditLedgerHealth` | `batch` | 条件过滤巡检负库存挂账/待补成本余额/待补进价采购行/未结批次/待验售后 |
