# 范围决策与默认值基线（Phase 1）

## 1. 架构与合同基线
- **应用形态**：单一 `magicPlatform` 模型定义应用（`name: "clearledger"`，`pkgPrefix: "clearLedger"`，`pkgPath: "/clearLedger"`，`runtimeType: "model-driven"`，`storage.engine: "postgresql"`，`version: "0.1.0-dev.1"`，`modelRevision: 1`）。
- **平台对齐基线**：对齐 `magicPlatform@26ede4c`、`magicRunner@59cce0d3`、`magicBase@2e4ed44` 最新能力与严格 JSON 合同（含授权/观察权限收敛与已合入的 `MP-02`/`MP-03`/`MP-04`/`MP-05`/`MP-08` 合同）。
- **Phase 1 权限边界说明**：单实例下写操作全部通过 CAS 具名动作严控；同实例读权暂不物理隔离进价（多角色门店严格按铁律 4 物理隔离进价时，按方案拆分为 `clearledger-trade` 与 `clearledger-finance` 或前置伴生 BFF）。

## 2. 已锁定的 §7.3 业务默认策略（持久化于 `storePolicy`）
1. **成本核算**：移动加权平均 + 后补进价锁定 **策略 B（当期差异单）**，不回溯改写历史销售单。
2. **负库存策略**：`allowNegativeStock = false`（默认严格拦截；门店可切换为 `true`，欠货记录 `negativeDebtQty` 并触发 `todo`）。
3. **采购杂费与套装**：默认 `landedCostMode = "expense_only"`；套装拆卖按比例分摊。
4. **批零价格优先级**：`preferMemoryPrice = true`（记忆价 → 等级价；零售客户严格屏蔽批发价与进价）。
5. **日结与锁账**：`enableDailyClosing = false`（按店可选启用）；`accountingPeriod` 设为 `locked` 时，全部过账与红冲脚本强制拦截 `bizDate <= lockBeforeDate`（`ERR_PERIOD_LOCKED`）。
6. **编码与条码**：单据自动编号交 `codeGenerator`（`STR-`/`WH-`/`SPU-`/`SKU-`/`PTY-`/`OB-`/`PO-`/`RB-`/`SO-`/`SHP-`/`AS-`/`PAY-`）；`skuItem.barcode` 为可空唯一字符串，保留前导零且空值存 `NULL`。

## 3. `MP-02`–`MP-08` 能力落地状态
- **`MP-02`（已落地）**：12 个 Go 功能块全部切换为条件化 `FilterEntityValue`（`params`/`in`/`pagination`）；过账与巡检动作启用 `budgetTier: "batch"`（`3000ms` / `32` 查询 / `200` 分页 / `200` 变更），单批明细上限提升至 `<= 50` 行；`purchase-price-patch`、`sku-change-barcode`、`inventory-matrix` 维持 `default` 档（`1000ms` / `16` 查询 / `100` 分页 / `64` 变更）。
- **`MP-03`（已落地）**：`styleMediaEvidence.storageUri`（jpeg/png/webp, 10 MiB）与 `paymentVoucher.evidenceUri`（jpeg/png/webp/pdf, 10 MiB）已声明 `writeRules.fileRefs` 受管文件引用。
- **`MP-04`（已落地）**：9 个主从详情页 `related-records` 已配置 `inlineEdit`（别名/地址允许新增与编辑，其余 7 张不可更新子表按父单状态开放行内新增，`related-allocs` 配套 `sku_cascade` 联动）。
- **`MP-05`（部分落地）**：12 个 Go 功能块全部通过 `output["error"]` 返回结构化 `ActionBusinessError`（`businessCode`/`message`/`details`）；`serviceExpose.capabilities` 暂保持纯 CRUD 5 键以对齐 `magicRunner/panel/biz` `validateModelDraftCapabilities` 与 4 个标准模拟应用（`action:<key>` 服务目录暴露待平台 `panel/biz` 同步扩展 `isSupportedEntityCapability` 与 `maxExecutionEntities*5` 后开启；工作台内 33 项具名实体动作与 CAS 角色完整保留）。
- **`MP-08`（已落地）**：`purchaseLine.writeRules.checks` 新增 `confirmed-price-required`（`costStatus == "confirmed"` 时 `unitPriceCents` 必填非空）。
