# CAS 授权模板覆盖矩阵（8 套模板）

所有动作角色键严格按 `entity-action-<sha256("/apps/entity-actions" + entity + "/" + action)>` 与 `app-action-<sha256("/apps/app-actions/" + action)>` 生成，并由 `tools/validate_package.py` 逐项复核。

| 模板 key | 名称 | `scene` | `subjectType` | 权限说明 |
| --- | --- | --- | --- | --- |
| `store-owner` | 店主（全权） | `usage` | `account` | 读写删 + 全部 33 项实体动作 + `audit-ledger-health` |
| `buyer` | 买手 | `usage` | `account` | 读写 + 款式/SKU/别名/采购/后补进价/矩阵 |
| `retail-sales` | 零售销售 | `usage` | `account` | 读写 + 矩阵/销售开单/挂单/取消/售后申请 |
| `warehouse-keeper` | 仓库与理货 | `usage` | `account` | 读写 + 矩阵/期初/收货分款/出库发货/退货验货/健康巡检 |
| `finance-auditor` | 财务 | `usage` | `account` | 读写 + 收付核销/红冲/后补进价/售后结单/健康巡检 |
| `readonly-auditor` | 只读审计员 | `usage` | `account` | `application-viewer`（无动作） |
| `terminal-ingestor` | 终端采集接入 | `usage` | `endpoint` | `application-data-read` + `application-data-write` + `portal-service-invoker`（**零动作权**） |
| `observation-ops` | 运行观察员 | `usage` | `account` | 日志/计数/待办只读观察权 |

## 内建权限收敛规则
- `authorization.permissions` 与页面挂载的内建只读观察块（`instance-todos` ↔ `builtin-todos.read`、`record-audit-log` ↔ `builtin-operation-logs.read`、`instance-counters` ↔ `builtin-counters.read`）保持双向严格一致，全部模板 `scene` 统一为 `"usage"`，并配置 `unauthorizedBehavior`（概览页 `"placeholder"`，详情页审计块 `"hide"`）。
