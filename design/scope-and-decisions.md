# 范围决策与默认值基线（Phase 1）

## 1. 架构与合同基线
- **应用形态**：单一 `magicPlatform` 模型定义应用（`name: "clearledger"`，`pkgPrefix: "clearLedger"`，`pkgPath: "/clearLedger"`，`runtimeType: "model-driven"`，`storage.engine: "postgresql"`，`version: "0.1.0-dev.1"`，`modelRevision: 1`）。
- **合同选择**：严格采用已核实的 `P-01`–`P-15` JSON 合同，确保严格 JSON 解码零未知字段；不猜测未核实的 `MP-02`–`MP-08` JSON 键名。
- **Phase 1 权限边界说明**：单实例下写操作全部通过 CAS 具名动作严控；同实例读权暂不物理隔离进价（多角色门店严格按铁律 4 物理隔离进价时，按方案拆分为 `clearledger-trade` 与 `clearledger-finance` 或前置伴生 BFF）。

## 2. 已锁定的 §7.3 业务默认策略（持久化于 `storePolicy`）
1. **成本核算**：移动加权平均 + 后补进价锁定 **策略 B（当期差异单）**，不回溯改写历史销售单。
2. **负库存策略**：`allowNegativeStock = false`（默认严格拦截；门店可切换为 `true`，欠货记录 `negativeDebtQty` 并触发 `todo`）。
3. **采购杂费与套装**：默认 `landedCostMode = "expense_only"`；套装拆卖按比例分摊。
4. **批零价格优先级**：`preferMemoryPrice = true`（记忆价 → 等级价；零售客户严格屏蔽批发价与进价）。
5. **日结与锁账**：`enableDailyClosing = false`（按店可选启用）；`accountingPeriod` 设为 `locked` 时，全部过账与红冲脚本强制拦截 `bizDate <= lockBeforeDate`（`ERR_PERIOD_LOCKED`）。
6. **编码与条码**：单据自动编号交 `codeGenerator`（`STR-`/`WH-`/`SPU-`/`SKU-`/`PTY-`/`OB-`/`PO-`/`RB-`/`SO-`/`SHP-`/`AS-`/`PAY-`）；`skuItem.barcode` 为可空唯一字符串，保留前导零且空值存 `NULL`。

## 3. `MP-02`–`MP-08` 预留升级位
- **`MP-02`**：全部 11 个 Go 功能块的 `FilterEntityValue` 调用处已标注 `// MP-02 upgrade hook`，待核实条件过滤 DTO 后即可替换内存筛选并放宽 `<= 15` 行单批上限。
- **`MP-03`**：`styleMediaEvidence.storageUri` 与 `paymentVoucher.evidenceUri` 待切换为受管 `magicFile` 引用控件。
- **`MP-04`**：主从单据（`po-detail`/`so-detail`/`receipt-detail`/`as-detail`/`pay-detail`）当前采用 `entity-summary` + `related-records`，待接入内联行编辑。
- **`MP-05`–`MP-08`**：人类 OAuth 动作 OpenAPI 与结构化 409/422 错误码前缀（`ERR_PERIOD_LOCKED`/`ERR_OVER_ALLOCATION`/`ERR_NEGATIVE_STOCK_BLOCKED`/`ERR_REFUND_EXCEEDS_NET`/`ERR_DUPLICATE_REFUND`/`ERR_VERSION_CONFLICT`）已统一规范；纯增量 Schema 升级支撑 Phase 2 扩展。
