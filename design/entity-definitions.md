# 实体定义与 11 维库存公式（31 实体）

## 1. 通用建模铁律
- 主键统一 `id (int64, snowflake)`；租户由平台 Namespace/DeploymentID 隔离，不手写 `tenant_id`。
- 审计列 `createdAt`/`createdBy`/`updatedAt`/`updatedBy` 为可空指针并由 `writeRules.audit` 维护。
- **严禁给可空字段、布尔字段或允许为 `0` 的库存/金额/差异列加 `req`**（`req` 会拒绝 `0`/`false`/`""`）。
- 金额统一以 `int64`（分）存储；日历日期（`bizDate`/`lockBeforeDate`）统一用 `string` + `writeRules.calendarDates`。
- `inventoryBalance.binCode` 未启用货位时固定填 `"DEFAULT"`。
- 全部 8 个明细/系统子表实体（`openingStockLine`、`purchaseLine`、`receiptAllocation`、`salesLine`、`shipmentItem`、`afterSaleLine`、`arApSettlement`、`partyPriceMemory`）关闭普通 HTTP `update`/`delete` 并收紧 `immutable` 关键外键与数量字段，防止绕过动作直接篡改已过账记录。
- 声明式 `writeRules` 守卫已全量启用：`references`（禁止引用归档款式、停用往来方及无效父单状态，且避开 `ScriptActionEffect` 子表回写期间的合法父态）、`assertions`（跨外键同款/同店/同仓/同原行 SKU 防串货一致性）、`anyNonNull`（`arApSettlement` 至少绑定一个业务单据外键）及 `checks`（锁账必填 `lockBeforeDate`、`pendingShipQty <= reservedQty`、`receivedQty <= orderedQty`、`shippedQty/cancelledQty <= qty`、`returnedQty <= shippedQty`、`refundPaidCents <= refundDueCents`、`unallocatedCents <= amountCents`）。

## 2. 11 维库存精确数学公式
- `availableQty = max(0, onHandGood - reservedQty)`
- `negativeDebtQty = max(0, reservedQty - onHandGood)`
- `pendingShipQty` 为已占用（`reservedQty`）中待出库发货子集：`0 <= pendingShipQty <= reservedQty`
- `purchaseInTransit`（采购在途）与 `onHandGood` 互斥；收货良品入库时增加 `onHandGood` 并 `purchaseInTransit = max(0, purchaseInTransit - goodQty)`
- `defectiveQty`（残次隔离）与 `onHandGood` 互斥；退货验货残次仅入 `defectiveQty`
- `borrowedInQty` / `lentOutQty` / `transferInTransit` / `returnPendingInspect` 各自独立核算，严禁前端直接相加

## 3. 31 实体分组清单
- **组织与策略（5）**：`store`、`warehouse`（含 `ledgerSeq`）、`storeWarehouseBinding`、`storePolicy`、`accountingPeriod`
- **商品与价目（6）**：`spuStyle`、`skuItem`、`styleAlias`、`styleMediaEvidence`、`priceBook`、`partyPriceMemory`
- **往来方（2）**：`party`（AR/AP 隔离，`masking` 脱敏手机号）、`partyAddress`
- **库存与期初（4）**：`inventoryBalance`、`inventoryLedger`（`appendOnly`）、`openingStockBatch`、`openingStockLine`
- **采购与成本（5）**：`purchaseOrder`、`purchaseLine`、`receiptBatch`、`receiptAllocation`、`skuCostLedger`（`appendOnly`）
- **销售、履约、售后与资金（9）**：`salesOrder`、`salesLine`（`computed`）、`shipment`、`shipmentItem`、`afterSalesOrder`、`afterSaleLine`（`computed`）、`paymentVoucher`、`arApSettlement`、`printSnapshot`（`appendOnly`）
