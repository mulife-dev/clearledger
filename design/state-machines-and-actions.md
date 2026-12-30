# 状态机与动作清单（33 实体动作 + 1 应用动作）

| 实体 | 初始态 | 具名动作 | 说明 |
| --- | --- | --- | --- |
| `accountingPeriod` | `open` | `lock`, `unlock` | 锁账/解锁（必填 `lockBeforeDate`） |
| `spuStyle` | `active` | `archive`, `restore` | 归档/恢复款式 |
| `skuItem` | `active` | `change-barcode` | 直接脚本动作（`to: ""`），改条码不改 SKU 身份并消除 `active -> active` 自转换 |
| `styleAlias` | `temp` | `confirm`, `disable` | 核实确认/停用别名 |
| `party` | `active` | `disable`, `enable` | 停用/启用往来方 |
| `inventoryBalance` | —（枚举 `status` 无状态机） | `inspect-matrix` | 直接脚本动作（只读色码 11 维矩阵）；取消 `writeRules.state` 以允许脚本更新 `status` |
| `openingStockBatch` | `draft` | `commit`, `cancel` | 过账期初（不变量 #6 零 AP） |
| `purchaseOrder` | `draft` | `confirm`, `close`, `cancel` | 确认在途与已定价应付 |
| `purchaseLine` | — | `patch-unit-price` | 直接脚本动作（策略 B 后补进价） |
| `receiptBatch` | `open` | `allocate`, `close-batch` | `allocate` 为直接脚本动作（`to: ""`）消除 `partial -> partial` 自转换；结批走 `close-batch` |
| `salesOrder` | `draft` | `preview-quote`, `park`, `confirm`, `mark-partial-shipped`, `mark-shipped`, `complete`, `cancel` | 新增 `mark-partial-shipped`、`mark-shipped` 供 `shipment.dispatch` 经 `operation: "action"` 级联推进状态 |
| `shipment` | `picking` | `pack`, `dispatch`, `sign` | 打包、拆/合包出库+级联销售状态+打印快照、签收 |
| `afterSalesOrder` | `requested` | `await-return`, `inspect-goods`, `close` | 货态/款态解耦，同价换货零现金（`goodsStatus` 由状态机推进，不在脚本字段中直接覆盖） |
| `paymentVoucher` | `draft` | `confirm`, `reverse` | 确认核销与红字反向冲销行（禁删除） |
| 应用级 (`appActions`) | — | `audit-ledger-health` | 只读账实健康巡检（`budgetTier: "batch"`，扫描 `inventoryBalance`/`purchaseLine`/`receiptBatch`/`afterSalesOrder`） |

## `MP-02` 与 `MP-05` 动作契约
- **分档预算**：过账与巡检动作（`openingStockBatch.commit`、`purchaseOrder.confirm`、`receiptBatch.allocate`/`close-batch`、`salesOrder.preview-quote`/`confirm`/`cancel`、`shipment.dispatch`、`afterSalesOrder.inspect-goods`、`paymentVoucher.confirm`/`reverse`、`audit-ledger-health`）声明 `budgetTier: "batch"`（`timeoutMs: 3000`, `maxReadQueries: 32`, `maxReadPageSize: 200`, `maxMutations: 200`）；单行/轻量动作（`purchaseLine.patch-unit-price`、`skuItem.change-barcode`、`inventoryBalance.inspect-matrix`）保持 `default` 档。
- **结构化错误与服务暴露口径**：全部 12 个功能块通过 `output["error"]` 返回规范化业务错误码；实体 `serviceExpose.capabilities` 暂保持纯 CRUD 5 键以通过 `magicRunner/panel/biz` `validateModelDraftCapabilities`（工作台内 33 项动作均正常声明于 `writeRules.actions` 与 `authorization.entityActions`，`action:<key>` 暴露待 `panel/biz` 放行）。
