# 状态机与动作清单（31 实体动作 + 1 应用动作）

| 实体 | 初始态 | 具名动作 | 说明 |
| --- | --- | --- | --- |
| `accountingPeriod` | `open` | `lock`, `unlock` | 锁账/解锁（必填 `lockBeforeDate`） |
| `spuStyle` | `active` | `archive`, `restore` | 归档/恢复款式 |
| `skuItem` | `active` | `change-barcode` | 改条码不改 SKU 身份 |
| `styleAlias` | `temp` | `confirm`, `disable` | 核实确认/停用别名 |
| `party` | `active` | `disable`, `enable` | 停用/启用往来方 |
| `inventoryBalance` | `normal` | `inspect-matrix` | 直接脚本动作（只读色码 11 维矩阵） |
| `openingStockBatch` | `draft` | `commit`, `cancel` | 过账期初（不变量 #6 零 AP） |
| `purchaseOrder` | `draft` | `confirm`, `close`, `cancel` | 确认在途与已定价应付 |
| `purchaseLine` | — | `patch-unit-price` | 直接脚本动作（策略 B 后补进价） |
| `receiptBatch` | `open` | `allocate`, `close-batch` | 整批分款守恒入库（排除 `shortage`） |
| `salesOrder` | `draft` | `preview-quote`, `park`, `confirm`, `complete`, `cancel` | 报价试算、挂单、占货、完结、取消释放 |
| `shipment` | `picking` | `pack`, `dispatch`, `sign` | 打包、拆/合包出库+打印快照、签收 |
| `afterSalesOrder` | `requested` | `await-return`, `inspect-goods`, `close` | 货态/款态解耦，同价换货零现金 |
| `paymentVoucher` | `draft` | `confirm`, `reverse` | 确认核销与红字反向冲销行（禁删除） |
| 应用级 (`appActions`) | — | `audit-ledger-health` | 只读账实健康巡检 |
