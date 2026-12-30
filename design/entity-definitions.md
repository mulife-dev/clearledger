# 实体定义与 11 维库存公式（31 实体）

## 1. 通用建模铁律
- 主键统一 `id (int64, snowflake)`；租户由平台 Namespace/DeploymentID 隔离，不手写 `tenant_id`。
- 审计列 `createdAt`/`createdBy`/`updatedAt`/`updatedBy` 为可空指针并由 `writeRules.audit` 维护。
- **严禁给可空字段、布尔字段或允许为 `0` 的库存/金额/差异列加 `req`**（`req` 会拒绝 `0`/`false`/`""`）。
- 金额统一以 `int64`（分）存储；日历日期（`bizDate`/`lockBeforeDate`）统一用 `string` + `writeRules.calendarDates`。
- `inventoryBalance.binCode` 未启用货位时固定填 `"DEFAULT"`。
- 全部 8 个明细/系统子表实体（`openingStockLine`、`purchaseLine`、`receiptAllocation`、`salesLine`、`shipmentItem`、`afterSaleLine`、`arApSettlement`、`partyPriceMemory`）关闭普通 HTTP `update`/`delete`（`partyPriceMemory` 同步关闭普通 HTTP `create`，仅由 `salesOrder.confirm` 维护）并按 `magicBase` 规则收紧 `immutable`（仅限非指针 `string` 与指针关系字段；数值/布尔字段由关闭 HTTP `update` 保护，7 个子表已移除数值/布尔 `immutable` 声明）。
- 声明式 `writeRules` 守卫已全量启用：`references`（禁止引用归档款式、停用往来方及无效父单状态，且避开 `ScriptActionEffect` 子表回写期间的合法父态）、`assertions`（跨外键同款/同店/同仓/同原行 SKU 防串货一致性）、`fileRefs`（`MP-03`：`styleMediaEvidence.storageUri` 与 `paymentVoucher.evidenceUri` 受管文件引用，上限 `10 MiB`）及 `checks`（锁账必填 `lockBeforeDate`、`pendingShipQty <= reservedQty`、`receivedQty <= orderedQty`、`shippedQty/cancelledQty <= qty`、`returnedQty <= shippedQty`、`refundPaidCents <= refundDueCents`、`unallocatedCents <= amountCents`，以及 `MP-08` `purchaseLine.confirmed-price-required` 条件非空校验）。因 `magicBase` 的 `anyNonNull` 仅支持可空 `float32`/`float64` 字段，`arApSettlement` 移除关系字段 `anyNonNull`，改为在结算脚本中校验至少绑定一张业务单据。
- `serviceExpose.capabilities`：严格保持纯 CRUD 5 键（`query`/`get`/`create`/`update`/`delete`），对齐 `magicRunner/panel/biz` `isSupportedEntityCapability` 与 4 个标准模拟应用；全部 33 项具名实体动作统一通过 `writeRules.actions` 与 `authorization.entityActions` 声明（`action:<key>` 暴露待 `panel/biz` 放行后再开启）；`entity-views/*.json` 的 `capabilities` 同样保持纯 CRUD。
- `inventoryBalance` 保留 `status` 枚举（`in=normal:negative_debt`）供库存待办与脚本写入，不声明 `writeRules.state` 状态机；所有 `scriptEffect.writeTargets[*].fields` 禁止包含 `version`、状态机字段、审计字段、`computed`、`codeGenerator` 及动作托管字段。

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
