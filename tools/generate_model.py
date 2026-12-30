#!/usr/bin/env python3
"""Deterministic generator for ClearLedger Phase 1 magicPlatform model package.

Strictly uses verified P-01..P-15 magicPlatform JSON contracts (no guessed keys).
Uses Python 3 standard library only.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import struct
import sys
import uuid
import zipfile
import zlib
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DEF_DIR = ROOT / "definition"
APP_DIR = DEF_DIR / "application"
ENT_DIR = APP_DIR / "entities"
BLK_DIR = APP_DIR / "blocks"
PAGE_DIR = APP_DIR / "pages"
ASSET_DIR = DEF_DIR / "assets"
PKG_DIR = ROOT / "package"
UNPACKED_DIR = PKG_DIR / "unpacked"

APP_KEY = "clearledger"
APP_SHOW_NAME = "清账 ClearLedger"
PKG_PREFIX = "clearLedger"
PKG_PATH = "/clearLedger"
APP_UUID = uuid.uuid5(uuid.NAMESPACE_URL, f"urn:magic:application:{APP_KEY}").hex
BUSINESS_VERSION = "0.1.0-dev.1"
MODEL_REVISION = 1
BUILTIN_CONTRACT_DIGEST = "sha256:b53d05b2fb0a50b6199273f81a3e736b74b244ddd670d4d2d26abb39a0060367"

# Exact built-in block IDs verified from magicPlatform reference model apps.
BLOCK_IDS = {
    "codeGenerator": "9262d7ba533f4678925ddbc9a063e33a",
    "operationlog": "09138b378904438fb8f97831fdfae761",
    "todo": "4f3db571b93d4d7c9fcf13f2a5f32b17",
    "totalizator": "43efe293712b4da38c4d85d1363b717e",
    "masking": "322ee39f8a7c4f90bd3e8f6e243d2821",
}

BLOCK_DEFS = [
    ("openingStockBatch.commit", "opening-commit/definition.json"),
    ("purchaseOrder.confirmOrder", "purchase-confirm/definition.json"),
    ("purchaseLine.patchUnitPrice", "purchase-price-patch/definition.json"),
    ("receiptBatch.commitAllocation", "receipt-allocate/definition.json"),
    ("salesOrder.previewQuote", "sales-preview-quote/definition.json"),
    ("salesOrder.reserveOrRelease", "sales-reserve-release/definition.json"),
    ("shipment.dispatch", "shipment-dispatch/definition.json"),
    ("afterSalesOrder.inspectGoods", "after-sales-inspect/definition.json"),
    ("paymentVoucher.settleOrReverse", "payment-settle-reverse/definition.json"),
    ("inventoryBalance.inspectMatrix", "inventory-matrix/definition.json"),
    ("skuItem.changeBarcode", "sku-change-barcode/definition.json"),
    ("clearLedger.auditLedgerHealth", "ledger-health-audit/definition.json"),
]


def sha256_bytes(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def compact_json(obj: Any) -> bytes:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def pretty_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=2) + "\n"


def entity_action_role_key(entity_path: str, action: str) -> str:
    raw = f"/apps/entity-actions{entity_path}/{action}".encode("utf-8")
    return "entity-action-" + hashlib.sha256(raw).hexdigest()


def app_action_role_key(action: str) -> str:
    raw = f"/apps/app-actions/{action}".encode("utf-8")
    return "app-action-" + hashlib.sha256(raw).hexdigest()


def field_def(
    name: str,
    show_name: str,
    type_name: str,
    *,
    is_ptr: bool = False,
    constraint: str = "",
    description: str = "",
    primary_key: bool = False,
    value_declare: str = "",
    lite: bool = True,
    ref_pkg: str = "",
) -> dict[str, Any]:
    views = ["detail", "lite"] if lite else ["detail"]
    return {
        "name": name,
        "showName": show_name,
        "description": description,
        "type": {
            "name": type_name,
            "pkgPath": ref_pkg,
            "description": "",
            "isPtr": is_ptr,
            "elemType": None,
        },
        "spec": {
            "fieldName": name,
            "primaryKey": primary_key,
            "valueDeclare": value_declare,
            "viewDeclare": views,
            "constraint": constraint,
            "defaultValue": None,
        },
    }


def id_field() -> dict[str, Any]:
    return field_def("id", "主键", "int64", primary_key=True, value_declare="snowflake")


def ref_field(name: str, show_name: str, target: str, *, required: bool = False, description: str = "引用同安装实例内目标", lite: bool = True) -> dict[str, Any]:
    return field_def(
        name,
        show_name,
        target,
        is_ptr=True,
        constraint="req" if required else "",
        description=description,
        lite=lite,
        ref_pkg=PKG_PATH,
    )


def version_field() -> dict[str, Any]:
    return field_def("version", "数据版本", "int64", constraint="req")


def audit_fields(*, include_update: bool = True) -> list[dict[str, Any]]:
    desc = "系统自动维护的审计字段，不可由客户端直接提交"
    out = [
        field_def("createdAt", "创建时间", "datetime", is_ptr=True, description=desc, lite=False),
        field_def("createdBy", "创建人", "string", is_ptr=True, constraint="max=256", description=desc, lite=False),
    ]
    if include_update:
        out.extend([
            field_def("updatedAt", "更新时间", "datetime", is_ptr=True, description=desc, lite=False),
            field_def("updatedBy", "更新人", "string", is_ptr=True, constraint="max=256", description=desc, lite=False),
        ])
    return out


def action_audit_fields(pairs: list[tuple[str, str, str, str]]) -> list[dict[str, Any]]:
    out = []
    for tf, tl, sf, sl in pairs:
        out.append(field_def(tf, tl, "datetime", is_ptr=True, lite=False))
        out.append(field_def(sf, sl, "string", is_ptr=True, constraint="max=256", lite=False))
    return out


def code_gen_block(entity: str, field_name: str, label: str, pattern: str) -> dict[str, Any]:
    owner = f"{PKG_PREFIX}.{entity}.{field_name}"
    return {
        "key": "codeGenerator",
        "id": BLOCK_IDS["codeGenerator"],
        "name": label,
        "stageInfo": {
            "startup": {
                "name": f"注册{label}",
                "eventID": "/generator/register/",
                "checkType": "preCheck",
                "input": {
                    "namespace": "*",
                    "owner": owner,
                    "name": label,
                    "pattern": pattern,
                    "initValue": "",
                },
                "output": {"errorCode": 0, "reason": ""},
            },
            "teardown": {
                "name": f"注销{label}",
                "eventID": "/generator/unregister/",
                "checkType": "preCheck",
                "input": {"namespace": "*", "owner": owner},
                "output": {"errorCode": 0, "reason": ""},
            },
            "functions": {
                "insert": {
                    "name": f"生成{label}",
                    "eventID": "/generator/refresh/code/",
                    "checkType": "preCheck",
                    "bindField": field_name,
                    "input": {
                        "namespace": "$referenceExtData.namespace",
                        "owner": owner,
                        "bindField": field_name,
                    },
                    "output": {"errorCode": 0, "reason": "", field_name: ""},
                }
            },
        },
    }


def op_log_block() -> dict[str, Any]:
    return {
        "key": "operationlog",
        "id": BLOCK_IDS["operationlog"],
        "name": "操作日志",
        "stageInfo": {
            "functions": {
                "*": {
                    "name": "操作日志",
                    "eventID": "/operation/logs",
                    "checkType": "postCheck",
                    "input": {"entity": "$referenceEntity", "value": "$referenceValue"},
                    "output": {},
                }
            }
        },
    }


def masking_block(field_name: str, label: str, mask_value: str = "***已脱敏***") -> dict[str, Any]:
    fn = lambda name: {
        "name": name,
        "eventID": "/value/mask/",
        "checkType": "postCheck",
        "bindField": field_name,
        "input": {"maskValue": mask_value},
        "output": {field_name: ""},
    }
    return {
        "key": "masking",
        "id": BLOCK_IDS["masking"],
        "name": label,
        "stageInfo": {
            "functions": {
                "query": fn(f"详情{label}"),
                "filter": fn(f"列表{label}"),
            }
        },
    }


def todo_block(
    label: str,
    status_field: str,
    pending: list[str],
    done: list[str],
    title_tpl: str,
    content_tpl: str,
    route: str,
    assignee_role: str,
) -> dict[str, Any]:
    payload = {
        "entity": "$referenceEntity",
        "value": "$referenceValue",
        "sourceIDField": "id",
        "statusField": status_field,
        "namespaceField": "namespace",
        "pendingStatuses": pending,
        "doneStatuses": done,
        "titleTemplate": title_tpl,
        "contentTemplate": content_tpl,
        "route": route,
        "sourceAction": "",
        "assigneeRole": assignee_role,
    }
    return {
        "key": "todo",
        "id": BLOCK_IDS["todo"],
        "name": label,
        "stageInfo": {
            "functions": {
                "insert": {"eventID": "/todos/sync/", "name": "同步待办", "checkType": "postCheck", "input": payload},
                "update": {"eventID": "/todos/sync/", "name": "同步待办", "checkType": "postCheck", "input": payload},
            }
        },
    }


def totalizator_block(entity: str, label: str, unit: str) -> dict[str, Any]:
    owner = f"{PKG_PREFIX}.{entity}.count"
    return {
        "key": "totalizator",
        "id": BLOCK_IDS["totalizator"],
        "name": label,
        "stageInfo": {
            "startup": {
                "name": f"注册{label}",
                "eventID": "/totalizator/register/",
                "checkType": "preCheck",
                "input": {"namespace": "*", "name": label, "unit": unit, "owner": owner, "trigger": "create_delete", "period": [1, 2, 3]},
                "output": {},
            },
            "teardown": {
                "name": f"注销{label}",
                "eventID": "/totalizator/unregister/",
                "checkType": "preCheck",
                "input": {"namespace": "*", "owner": owner, "trigger": "create_delete", "period": [1, 2, 3]},
                "output": {},
            },
            "functions": {
                "insert": {
                    "name": f"新增{label}",
                    "eventID": "/totalizator/refresh/",
                    "checkType": "postCheck",
                    "input": {"namespace": "$referenceExtData.namespace", "owner": owner, "trigger": "create_delete", "action": "insert"},
                    "output": {},
                },
                "delete": {
                    "name": f"删除{label}",
                    "eventID": "/totalizator/refresh/",
                    "checkType": "postCheck",
                    "input": {"namespace": "$referenceExtData.namespace", "owner": owner, "trigger": "create_delete", "action": "delete"},
                    "output": {},
                },
            },
        },
    }


def make_caps(query: bool = True, get: bool = True, create: bool = True, update: bool = True, delete: bool = False) -> dict[str, Any]:
    return {
        "enabled": True,
        "capabilities": [
            {"key": "query", "enabled": query},
            {"key": "get", "enabled": get},
            {"key": "create", "enabled": create},
            {"key": "update", "enabled": update},
            {"key": "delete", "enabled": delete},
        ],
    }


def make_entity(
    name: str,
    show_name: str,
    description: str,
    fields: list[dict[str, Any]],
    *,
    unique: list[dict[str, Any]] | None = None,
    indexes: list[dict[str, Any]] | None = None,
    blocks: list[dict[str, Any]] | None = None,
    caps: dict[str, Any] | None = None,
    write_rules: dict[str, Any] | None = None,
) -> dict[str, Any]:
    wr = write_rules or {"apiVersion": "magic.entity-write-rules/v1", "appendOnly": False, "versionField": "version"}
    expose = json.loads(json.dumps(caps or make_caps()))
    if expose.get("enabled"):
        existing_keys = {c["key"] for c in expose.get("capabilities", [])}
        for act in wr.get("actions", []):
            akey = f"action:{act['key']}"
            if akey not in existing_keys:
                expose["capabilities"].append({"key": akey, "enabled": True})
                existing_keys.add(akey)
    return {
        "id": 0,
        "name": name,
        "showName": show_name,
        "icon": "",
        "pkgPath": PKG_PATH,
        "description": description,
        "fields": fields,
        "uniqueConstraints": unique or [],
        "indexes": indexes or [],
        "blockInfo": blocks or [],
        "serviceExpose": expose,
        "version": BUSINESS_VERSION,
        "createTime": 0,
        "updateTime": 0,
        "writeRules": wr,
    }


def audit_rule(*, include_update: bool = True) -> dict[str, str]:
    r = {"createdAtField": "createdAt", "createdByField": "createdBy"}
    if include_update:
        r["updatedAtField"] = "updatedAt"
        r["updatedByField"] = "updatedBy"
    return r


def script_eff(
    script_key: str,
    reads: list[str],
    writes: list[dict[str, Any]],
    timeout_ms: int | None = None,
    *,
    budget_tier: str = "default",
) -> dict[str, Any]:
    targets = []
    for w in writes:
        t: dict[str, Any] = {
            "entity": f"{PKG_PATH}/{w['entity']}" if not w["entity"].startswith("/") else w["entity"],
            "operations": w["operations"],
        }
        if w.get("fields"):
            t["fields"] = w["fields"]
        if w.get("actions"):
            t["actions"] = w["actions"]
        targets.append(t)
    eff: dict[str, Any] = {
        "apiVersion": "magic.script-action-effect/v1",
        "scriptKey": script_key,
        "allowedReadEntities": [f"{PKG_PATH}/{r}" if not r.startswith("/") else r for r in reads],
        "writeTargets": targets,
    }
    if budget_tier == "batch":
        eff["budgetTier"] = "batch"
        eff["timeoutMs"] = timeout_ms if timeout_ms is not None else 3000
        eff["maxReadQueries"] = 32
        eff["maxReadPageSize"] = 200
        eff["maxMutations"] = 200
    else:
        eff["timeoutMs"] = timeout_ms if timeout_ms is not None else 1000
    return eff


def build_entities() -> list[dict[str, Any]]:
    entities: list[dict[str, Any]] = []

    # 1. store
    entities.append(make_entity(
        "store", "门店渠道", "商户下属实体门店、档口或线上渠道主体。",
        [
            id_field(),
            field_def("storeCode", "门店编码", "string", constraint="req,max=64"),
            field_def("name", "门店名称", "string", constraint="req,max=128"),
            field_def("storeType", "渠道类型", "string", constraint="req,max=32,in=retail_store:wholesale_stall:online"),
            field_def("status", "状态", "string", constraint="req,max=32,in=active:inactive"),
            *audit_fields(),
            version_field(),
        ],
        unique=[{"name": "uq_cl_store_code", "fields": ["storeCode"]}],
        blocks=[code_gen_block("store", "storeCode", "门店编码生成", "STR-{fixed(4):1000}"), op_log_block()],
        write_rules={
            "apiVersion": "magic.entity-write-rules/v1", "appendOnly": False, "versionField": "version",
            "immutable": ["storeCode"], "nonBlank": ["name"], "audit": audit_rule(),
        },
    ))

    # 2. warehouse
    entities.append(make_entity(
        "warehouse", "实体仓库", "按仓严格隔离的库存物理容器，维护单调递增 ledgerSeq 供盘点并发校验。",
        [
            id_field(),
            field_def("warehouseCode", "仓库编码", "string", constraint="req,max=64"),
            field_def("name", "仓库名称", "string", constraint="req,max=128"),
            field_def("address", "仓库地址", "string", is_ptr=True, constraint="max=256", lite=False),
            field_def("ledgerSeq", "流水并发序号", "int64", description="由库存过账脚本原子递增，盘点并发防覆盖围栏"),
            field_def("status", "状态", "string", constraint="req,max=32,in=active:inactive"),
            *audit_fields(),
            version_field(),
        ],
        unique=[{"name": "uq_cl_warehouse_code", "fields": ["warehouseCode"]}],
        blocks=[code_gen_block("warehouse", "warehouseCode", "仓库编码生成", "WH-{fixed(4):1000}"), op_log_block()],
        write_rules={
            "apiVersion": "magic.entity-write-rules/v1", "appendOnly": False, "versionField": "version",
            "immutable": ["warehouseCode"], "nonBlank": ["name"], "audit": audit_rule(),
        },
    ))

    # 3. storeWarehouseBinding
    entities.append(make_entity(
        "storeWarehouseBinding", "仓店绑定", "支持多门店共用同一实体仓的绑定关系表。",
        [
            id_field(),
            field_def("bindingKey", "绑定唯一键", "string", constraint="req,max=128"),
            ref_field("storeId", "门店", "store", required=True),
            ref_field("warehouseId", "仓库", "warehouse", required=True),
            field_def("isDefault", "默认履约仓", "boolean"),
            field_def("status", "状态", "string", constraint="req,max=32,in=active:inactive"),
            *audit_fields(),
            version_field(),
        ],
        unique=[{"name": "uq_cl_sw_bind", "fields": ["bindingKey"]}],
        write_rules={
            "apiVersion": "magic.entity-write-rules/v1", "appendOnly": False, "versionField": "version",
            "immutable": ["bindingKey"], "audit": audit_rule(),
            "references": [
                {"field": "storeId", "targetField": "status", "allowed": ["active"]},
                {"field": "warehouseId", "targetField": "status", "allowed": ["active"]},
            ],
        },
    ))

    # 4. storePolicy
    entities.append(make_entity(
        "storePolicy", "门店策略开关", "固化 ClearLedger §7.3 默认策略，支持按门店运行期调整。",
        [
            id_field(),
            field_def("policyKey", "策略键", "string", constraint="req,max=64"),
            ref_field("storeId", "门店", "store", required=True),
            field_def("allowNegativeStock", "允许临时负库存", "boolean", description="默认 false（严格拦截）"),
            field_def("costMethod", "成本核算方法", "string", constraint="req,max=32,in=moving_weighted_avg"),
            field_def("delayedPriceStrategy", "后补进价策略", "string", constraint="req,max=32,in=strategy_b_diff:strategy_a_retro"),
            field_def("landedCostMode", "采购杂费默认归属", "string", constraint="req,max=32,in=expense_only:by_qty:by_amount"),
            field_def("preferMemoryPrice", "优先带出客户记忆价", "boolean", description="默认 true"),
            field_def("enableDailyClosing", "启用打烊日结", "boolean", description="默认 false（可选启用）"),
            *audit_fields(),
            version_field(),
        ],
        unique=[{"name": "uq_cl_policy_key", "fields": ["policyKey"]}],
        blocks=[op_log_block()],
        write_rules={
            "apiVersion": "magic.entity-write-rules/v1", "appendOnly": False, "versionField": "version",
            "immutable": ["policyKey"], "audit": audit_rule(),
            "references": [
                {"field": "storeId", "targetField": "status", "allowed": ["active"]},
            ],
        },
    ))

    # 5. accountingPeriod
    entities.append(make_entity(
        "accountingPeriod", "财务锁账期", "按门店维护锁账日期（calendarDates YYYY-MM-DD），锁账日及之前禁止一切过账与红冲。",
        [
            id_field(),
            field_def("periodKey", "账期标识", "string", constraint="req,max=64"),
            ref_field("storeId", "门店", "store", required=True),
            field_def("lockBeforeDate", "锁账截止日", "string", is_ptr=True, constraint="max=10"),
            field_def("status", "锁账状态", "string", constraint="req,max=32,in=open:locked"),
            *action_audit_fields([("lockedAt", "锁账时间", "lockedBy", "锁账人")]),
            *audit_fields(),
            version_field(),
        ],
        unique=[{"name": "uq_cl_period_key", "fields": ["periodKey"]}],
        blocks=[op_log_block()],
        caps=make_caps(query=True, get=True, create=True, update=False, delete=False),
        write_rules={
            "apiVersion": "magic.entity-write-rules/v1", "appendOnly": False, "versionField": "version",
            "immutable": ["periodKey"], "calendarDates": ["lockBeforeDate"], "audit": audit_rule(),
            "references": [
                {"field": "storeId", "targetField": "status", "allowed": ["active"]},
            ],
            "checks": [
                {"key": "lock-date-required", "field": "lockBeforeDate", "operator": "nonBlank", "when": {"field": "status", "in": ["locked"]}},
            ],
            "state": {
                "field": "status", "initial": "open",
                "transitions": [{"from": "open", "to": "locked"}, {"from": "locked", "to": "open"}],
            },
            "actions": [
                {
                    "key": "lock", "from": "open", "to": "locked",
                    "timeField": "lockedAt", "subjectField": "lockedBy",
                    "inputFields": ["lockBeforeDate"], "nonBlankInputs": ["lockBeforeDate"],
                    "showName": "启用锁账", "description": "锁定截止日及之前的历史业务过账",
                    "tone": "danger", "priority": 90,
                    "confirm": {"required": True, "title": "确认财务锁账", "message": "锁账后该截止日及之前单据禁止直接过账或红冲，是否继续？"},
                },
                {
                    "key": "unlock", "from": "locked", "to": "open",
                    "showName": "解除锁账", "description": "店主授权解除当前门店锁账",
                    "tone": "default", "priority": 40,
                    "confirm": {"required": True, "title": "确认解除锁账", "message": "解除锁账后历史日期将重新允许过账，请确认已获店主授权。"},
                },
            ],
        },
    ))

    # 6. spuStyle
    entities.append(make_entity(
        "spuStyle", "商品款档案 (SPU)", "商户级服装款式主档案，禁止凭同名自动并款。",
        [
            id_field(),
            field_def("styleCode", "款号", "string", constraint="req,max=64"),
            field_def("name", "款名", "string", constraint="req,max=128"),
            field_def("category", "品类", "string", constraint="req,max=64"),
            field_def("season", "季节", "string", is_ptr=True, constraint="max=32"),
            field_def("fabric", "面料", "string", is_ptr=True, constraint="max=128", lite=False),
            field_def("collar", "领口", "string", is_ptr=True, constraint="max=64", lite=False),
            field_def("silhouette", "版型/工艺特征", "string", is_ptr=True, constraint="max=256", lite=False),
            field_def("notes", "备注", "string", is_ptr=True, constraint="max=512", lite=False),
            ref_field("defaultSupplierId", "默认供应商", "party", lite=False),
            field_def("status", "状态", "string", constraint="req,max=32,in=active:archived"),
            *audit_fields(),
            version_field(),
        ],
        unique=[{"name": "uq_cl_spu_code", "fields": ["styleCode"]}],
        blocks=[code_gen_block("spuStyle", "styleCode", "款号生成", "SPU-{YYYYMMDD}-{fixed(4):1000}"), op_log_block()],
        write_rules={
            "apiVersion": "magic.entity-write-rules/v1", "appendOnly": False, "versionField": "version",
            "immutable": ["styleCode"], "nonBlank": ["name"], "audit": audit_rule(),
            "references": [
                {"field": "defaultSupplierId", "targetField": "status", "allowed": ["active"]},
            ],
            "state": {
                "field": "status", "initial": "active",
                "transitions": [{"from": "active", "to": "archived"}, {"from": "archived", "to": "active"}],
            },
            "actions": [
                {"key": "archive", "from": "active", "to": "archived", "showName": "归档款式", "description": "归档停用该款", "tone": "danger", "priority": 30,
                 "confirm": {"required": True, "title": "确认归档款式", "message": "归档后保留历史账务追溯，是否确认？"}},
                {"key": "restore", "from": "archived", "to": "active", "showName": "恢复启用", "description": "重新启用已归档款式", "tone": "primary", "priority": 80},
            ],
        },
    ))

    # 7. skuItem
    entities.append(make_entity(
        "skuItem", "商品 SKU（色码）", "仅建实际存在的色码 SKU；sizeSystem 隔离确保 42 ≠ EU 42；条码可空唯一保留前导零。",
        [
            id_field(),
            field_def("skuCode", "SKU 编码", "string", constraint="req,max=64"),
            ref_field("spuId", "所属款式", "spuStyle", required=True),
            field_def("colorName", "颜色", "string", constraint="req,max=64"),
            field_def("colorFamily", "色系", "string", is_ptr=True, constraint="max=32", lite=False),
            field_def("sizeSystem", "尺码体系", "string", constraint="req,max=32,in=alpha:cn_num:eu:height_bust:free:custom"),
            field_def("sizeRaw", "原始尺码", "string", constraint="req,max=32"),
            field_def("sizeNorm", "规范尺码", "string", is_ptr=True, constraint="max=32"),
            field_def("unit", "单位", "string", constraint="req,max=16"),
            field_def("barcode", "条码", "string", is_ptr=True, constraint="max=64", description="可空唯一，保留前导零，空值存 NULL"),
            field_def("supplierSupplyStatus", "供方供货态", "string", constraint="req,max=32,in=available:discontinued"),
            field_def("status", "状态", "string", constraint="req,max=32,in=active:archived"),
            *audit_fields(),
            version_field(),
        ],
        unique=[
            {"name": "uq_cl_sku_code", "fields": ["skuCode"]},
            {"name": "uq_cl_sku_barcode", "fields": ["barcode"]},
            {"name": "uq_cl_sku_variant", "fields": ["spuId", "colorName", "sizeSystem", "sizeRaw"]},
        ],
        blocks=[code_gen_block("skuItem", "skuCode", "SKU编码生成", "SKU-{YYYYMMDD}-{fixed(4):1000}"), op_log_block()],
        write_rules={
            "apiVersion": "magic.entity-write-rules/v1", "appendOnly": False, "versionField": "version",
            "immutable": ["skuCode"], "audit": audit_rule(),
            "references": [
                {"field": "spuId", "targetField": "status", "allowed": ["active"]},
            ],
            "state": {
                "field": "status", "initial": "active",
                "transitions": [{"from": "active", "to": "archived"}],
            },
            "actions": [
                {
                    "key": "change-barcode", "to": "",
                    "showName": "变更条码", "description": "直接脚本动作：变更现役条码而不改变 SKU 身份（保留前导零）",
                    "tone": "default", "priority": 60,
                    "parameters": [
                        {"name": "barcode", "showName": "新条码", "type": "string", "required": True, "placeholder": "例如 00123456（保留前导零）"},
                    ],
                    "confirm": {"required": True, "title": "确认变更条码", "message": "历史单据将保留原 SKU 身份，新条码立即生效，是否继续？"},
                    "scriptEffect": script_eff(
                        "skuItem.changeBarcode",
                        ["skuItem"],
                        [
                            {"entity": "skuItem", "operations": ["update"], "fields": ["barcode"]},
                        ],
                    ),
                }
            ],
        },
    ))

    # 8. styleAlias
    entities.append(make_entity(
        "styleAlias", "款式别名", "区分整款/单色/单码/批次别名；临时别名需核实后才转 confirmed。",
        [
            id_field(),
            field_def("aliasKey", "别名键", "string", constraint="req,max=64"),
            ref_field("spuId", "款式", "spuStyle", required=True),
            ref_field("skuId", "SKU", "skuItem"),
            field_def("aliasText", "别名", "string", constraint="req,max=128"),
            field_def("scope", "作用域", "string", constraint="req,max=32,in=style:color:sku:batch"),
            field_def("status", "状态", "string", constraint="req,max=32,in=temp:confirmed:disabled"),
            *audit_fields(),
            version_field(),
        ],
        unique=[{"name": "uq_cl_alias_key", "fields": ["aliasKey"]}],
        write_rules={
            "apiVersion": "magic.entity-write-rules/v1", "appendOnly": False, "versionField": "version",
            "immutable": ["aliasKey"], "nonBlank": ["aliasText"], "audit": audit_rule(),
            "references": [
                {"field": "spuId", "targetField": "status", "allowed": ["active"]},
                {"field": "skuId", "targetField": "status", "allowed": ["active"]},
            ],
            "assertions": [
                {"key": "sku-spu", "left": ["skuId", "spuId"], "right": ["spuId"], "when": {"field": "skuId", "present": True}},
            ],
            "state": {
                "field": "status", "initial": "temp",
                "transitions": [{"from": "temp", "to": "confirmed"}, {"from": "temp", "to": "disabled"}, {"from": "confirmed", "to": "disabled"}],
            },
            "actions": [
                {"key": "confirm", "from": "temp", "to": "confirmed", "showName": "确认别名", "description": "核实通过临时别名", "tone": "primary", "priority": 90},
                {"key": "disable", "fromStates": ["temp", "confirmed"], "to": "disabled", "showName": "停用别名", "description": "停用误导别名", "tone": "danger", "priority": 30},
            ],
        },
    ))

    # 9. styleMediaEvidence
    entities.append(make_entity(
        "styleMediaEvidence", "款图与媒体证据", "存储 magicFile 受管 bound_ 文件引用与 SHA-256 摘要，禁止外部 URL。",
        [
            id_field(),
            field_def("evidenceKey", "证据键", "string", constraint="req,max=64"),
            ref_field("spuId", "款式", "spuStyle", required=True),
            ref_field("skuId", "SKU", "skuItem"),
            field_def("mediaType", "证据类型", "string", constraint="req,max=32,in=physical:catalog:chat_crop:detail:match"),
            field_def("storageUri", "受管文件引用", "string", constraint="req,max=512", description="magicFile 受管 bound_ 文件引用"),
            field_def("sha256", "内容摘要", "string", constraint="req,max=80"),
            field_def("isCover", "主图", "boolean"),
            field_def("sourceRef", "来源引用", "string", is_ptr=True, constraint="max=128", lite=False),
            *audit_fields(),
            version_field(),
        ],
        unique=[
            {"name": "uq_cl_media_key", "fields": ["evidenceKey"]},
            {"name": "uq_cl_media_spu_sha", "fields": ["spuId", "sha256"]},
        ],
        write_rules={
            "apiVersion": "magic.entity-write-rules/v1", "appendOnly": False, "versionField": "version",
            "immutable": ["evidenceKey", "sha256"], "audit": audit_rule(),
            "fileRefs": [
                {"field": "storageUri", "maxBytes": 10485760, "allowedContentTypes": ["image/jpeg", "image/png", "image/webp"]},
            ],
            "references": [
                {"field": "spuId", "targetField": "status", "allowed": ["active"]},
                {"field": "skuId", "targetField": "status", "allowed": ["active"]},
            ],
            "assertions": [
                {"key": "sku-spu", "left": ["skuId", "spuId"], "right": ["spuId"], "when": {"field": "skuId", "present": True}},
            ],
        },
    ))

    # 10. priceBook
    entities.append(make_entity(
        "priceBook", "批零多级价目表", "金额统一以分（int64）存储，界面按 scale=100 展示元。",
        [
            id_field(),
            field_def("priceKey", "价目键", "string", constraint="req,max=64"),
            ref_field("storeId", "门店覆盖", "store"),
            ref_field("skuId", "SKU", "skuItem", required=True),
            field_def("priceTier", "价格等级", "string", constraint="req,max=32,in=tag:retail:vip:wholesale_single:wholesale_pack"),
            field_def("amountCents", "价格(分)", "int64", constraint="min=0"),
            field_def("minPackQty", "打包起批件数", "int64", constraint="min=0"),
            field_def("status", "状态", "string", constraint="req,max=32,in=active:inactive"),
            *audit_fields(),
            version_field(),
        ],
        unique=[{"name": "uq_cl_price_key", "fields": ["priceKey"]}],
        blocks=[op_log_block()],
        write_rules={
            "apiVersion": "magic.entity-write-rules/v1", "appendOnly": False, "versionField": "version",
            "immutable": ["priceKey"], "audit": audit_rule(),
            "references": [
                {"field": "storeId", "targetField": "status", "allowed": ["active"]},
                {"field": "skuId", "targetField": "status", "allowed": ["active"]},
            ],
        },
    ))

    # 11. partyPriceMemory
    entities.append(make_entity(
        "partyPriceMemory", "客户历史记忆价", "按客户与 SKU 记录最近成交价（分）。",
        [
            id_field(),
            field_def("memoryKey", "记忆价键", "string", constraint="req,max=128"),
            ref_field("partyId", "客户", "party", required=True),
            ref_field("skuId", "SKU", "skuItem", required=True),
            field_def("lastUnitPriceCents", "最近成交价(分)", "int64", constraint="min=0"),
            field_def("lastOrderCode", "最近单号", "string", is_ptr=True, constraint="max=64"),
            *audit_fields(),
            version_field(),
        ],
        unique=[{"name": "uq_cl_mem_key", "fields": ["memoryKey"]}],
        caps=make_caps(query=True, get=True, create=False, update=False, delete=False),
        write_rules={
            "apiVersion": "magic.entity-write-rules/v1", "appendOnly": False, "versionField": "version",
            "immutable": ["memoryKey", "partyId", "skuId"], "audit": audit_rule(),
            "references": [
                {"field": "partyId", "targetField": "status", "allowed": ["active"]},
                {"field": "skuId", "targetField": "status", "allowed": ["active"]},
            ],
        },
    ))

    # 12. party
    entities.append(make_entity(
        "party", "往来方档案", "统一客户/供应商主体（支持双身份，购销 AR/AP 账本严格隔离），手机号默认脱敏。",
        [
            id_field(),
            field_def("partyCode", "往来编码", "string", constraint="req,max=64"),
            field_def("partyType", "身份类型", "string", constraint="req,max=32,in=customer:supplier:both"),
            field_def("name", "名称", "string", constraint="req,max=128"),
            field_def("nickname", "昵称/简称", "string", is_ptr=True, constraint="max=64"),
            field_def("phone", "手机号", "string", is_ptr=True, constraint="max=32"),
            field_def("phoneTail", "手机尾号", "string", is_ptr=True, constraint="max=8"),
            field_def("priceTier", "默认价级", "string", constraint="req,max=32,in=retail:vip:wholesale_single:wholesale_pack"),
            field_def("settlementMode", "结算模式", "string", constraint="req,max=32,in=cash:monthly"),
            field_def("arBalanceCents", "应收余额(分)", "int64"),
            field_def("apBalanceCents", "应付余额(分)", "int64"),
            field_def("status", "状态", "string", constraint="req,max=32,in=active:disabled"),
            *audit_fields(),
            version_field(),
        ],
        unique=[{"name": "uq_cl_party_code", "fields": ["partyCode"]}],
        blocks=[
            code_gen_block("party", "partyCode", "往来编码生成", "PTY-{fixed(5):10000}"),
            masking_block("phone", "手机号脱敏", "***已脱敏***"),
            op_log_block(),
        ],
        write_rules={
            "apiVersion": "magic.entity-write-rules/v1", "appendOnly": False, "versionField": "version",
            "immutable": ["partyCode"], "nonBlank": ["name"], "audit": audit_rule(),
            "state": {
                "field": "status", "initial": "active",
                "transitions": [{"from": "active", "to": "disabled"}, {"from": "disabled", "to": "active"}],
            },
            "actions": [
                {"key": "disable", "from": "active", "to": "disabled", "showName": "停用往来方", "description": "停用后不可新开单", "tone": "danger", "priority": 30},
                {"key": "enable", "from": "disabled", "to": "active", "showName": "重新启用", "description": "恢复往来方交易资格", "tone": "primary", "priority": 80},
            ],
        },
    ))

    # 13. partyAddress
    entities.append(make_entity(
        "partyAddress", "往来方多地址", "单客支持多条收/发地址，订单下单快照地址，改当单不覆地址库。",
        [
            id_field(),
            field_def("addressKey", "地址键", "string", constraint="req,max=64"),
            ref_field("partyId", "往来方", "party", required=True),
            field_def("role", "地址角色", "string", constraint="req,max=32,in=sender:receiver"),
            field_def("contactName", "联系人", "string", constraint="req,max=64"),
            field_def("phone", "联系电话", "string", constraint="req,max=32"),
            field_def("fullAddress", "详细地址", "string", constraint="req,max=512"),
            field_def("isDefault", "默认地址", "boolean"),
            *audit_fields(),
            version_field(),
        ],
        unique=[{"name": "uq_cl_addr_key", "fields": ["addressKey"]}],
        write_rules={
            "apiVersion": "magic.entity-write-rules/v1", "appendOnly": False, "versionField": "version",
            "immutable": ["addressKey"], "audit": audit_rule(),
            "references": [
                {"field": "partyId", "targetField": "status", "allowed": ["active"]},
            ],
        },
    ))

    # 14. inventoryBalance (11-dim stock balance; ordinary update/delete CLOSED)
    entities.append(make_entity(
        "inventoryBalance", "11 维多态库存余额", "仅由具名过账脚本原子变更（关闭普通 update/delete）；binCode 默认 DEFAULT。",
        [
            id_field(),
            field_def("balanceKey", "余额唯一键", "string", constraint="req,max=160"),
            ref_field("warehouseId", "仓库", "warehouse", required=True),
            ref_field("skuId", "SKU", "skuItem", required=True),
            field_def("binCode", "货位码", "string", constraint="req,max=32"),
            field_def("onHandGood", "自有正品实存", "int64"),
            field_def("reservedQty", "已占用", "int64"),
            field_def("availableQty", "当前可用", "int64"),
            field_def("pendingShipQty", "待发货", "int64"),
            field_def("purchaseInTransit", "采购在途", "int64"),
            field_def("transferInTransit", "调拨在途", "int64"),
            field_def("returnPendingInspect", "售后待验", "int64"),
            field_def("defectiveQty", "残次隔离", "int64"),
            field_def("borrowedInQty", "借入代管", "int64"),
            field_def("lentOutQty", "借出在外", "int64"),
            field_def("negativeDebtQty", "负库存挂账", "int64"),
            field_def("movingAvgCostCents", "移动加权成本(分)", "int64"),
            field_def("costStatus", "成本状态", "string", constraint="req,max=32,in=pending:confirmed"),
            field_def("status", "库存状态", "string", constraint="req,max=32,in=normal:negative_debt"),
            *audit_fields(),
            version_field(),
        ],
        unique=[
            {"name": "uq_cl_inv_key", "fields": ["balanceKey"]},
            {"name": "uq_cl_inv_wh_sku_bin", "fields": ["warehouseId", "skuId", "binCode"]},
        ],
        blocks=[
            todo_block(
                "负库存挂账待办", "status", ["negative_debt"], ["normal"],
                "负库存挂账：{balanceKey}", "库存 {balanceKey} 当前存在负库存挂账，请及时补录采购验收或期初。",
                "/inventory", "warehouse-keeper",
            ),
            op_log_block(),
        ],
        caps=make_caps(query=True, get=True, create=False, update=False, delete=False),
        write_rules={
            "apiVersion": "magic.entity-write-rules/v1", "appendOnly": False, "versionField": "version",
            "immutable": ["balanceKey"], "audit": audit_rule(),
            "checks": [
                {"key": "pending-lte-reserved", "field": "pendingShipQty", "operator": "lte", "otherField": "reservedQty"},
            ],
            "actions": [
                {
                    "key": "inspect-matrix", "to": "",
                    "showName": "查看色码矩阵", "description": "汇总同款全色码 11 维库存矩阵（只读）",
                    "tone": "default", "priority": 80,
                    "scriptEffect": script_eff("inventoryBalance.inspectMatrix", ["skuItem", "spuStyle", "inventoryBalance"], []),
                }
            ],
        },
    ))

    # 15. inventoryLedger (appendOnly)
    entities.append(make_entity(
        "inventoryLedger", "不可变库存流水账", "纯追加（appendOnly），支持任意时间点账实还原。",
        [
            id_field(),
            field_def("ledgerNo", "流水号", "string", constraint="req,max=96"),
            ref_field("warehouseId", "仓库", "warehouse", required=True),
            ref_field("skuId", "SKU", "skuItem", required=True),
            field_def("binCode", "货位码", "string", constraint="req,max=32"),
            field_def("bucket", "变动口径", "string", constraint="req,max=32,in=on_hand_good:reserved:purchase_in_transit:defective"),
            field_def("deltaQty", "变动数量", "int64"),
            field_def("balanceBefore", "变动前", "int64"),
            field_def("balanceAfter", "变动后", "int64"),
            field_def("refType", "来源类型", "string", constraint="req,max=32,in=opening_balance:purchase_receipt:sales_reserve:sales_release:sales_dispatch:after_sales_return"),
            field_def("refCode", "来源单号", "string", constraint="req,max=96"),
            field_def("unitCostCents", "单位成本(分)", "int64"),
            field_def("bizDate", "业务日期", "string", constraint="req,max=10"),
            *audit_fields(include_update=False),
            version_field(),
        ],
        unique=[{"name": "uq_cl_ledger_no", "fields": ["ledgerNo"]}],
        indexes=[{"name": "ix_cl_ledger_wh_date", "fields": ["bizDate"]}],
        caps=make_caps(query=True, get=True, create=False, update=False, delete=False),
        write_rules={
            "apiVersion": "magic.entity-write-rules/v1", "appendOnly": True, "versionField": "version",
            "immutable": ["ledgerNo"], "calendarDates": ["bizDate"], "audit": audit_rule(include_update=False),
        },
    ))

    # 16. openingStockBatch
    entities.append(make_entity(
        "openingStockBatch", "期初库存建账批次", "渐进式期初入库（不变量 #6：零采购额、零供应商应付）。",
        [
            id_field(),
            field_def("batchNo", "期初单号", "string", constraint="req,max=64"),
            ref_field("storeId", "门店", "store", required=True),
            ref_field("warehouseId", "仓库", "warehouse", required=True),
            field_def("bizDate", "业务日期", "string", constraint="req,max=10"),
            field_def("notes", "备注", "string", is_ptr=True, constraint="max=256", lite=False),
            field_def("status", "状态", "string", constraint="req,max=32,in=draft:committed:cancelled"),
            *action_audit_fields([("committedAt", "过账时间", "committedBy", "过账人")]),
            *audit_fields(),
            version_field(),
        ],
        unique=[{"name": "uq_cl_ob_no", "fields": ["batchNo"]}],
        blocks=[code_gen_block("openingStockBatch", "batchNo", "期初单号生成", "OB-{YYYYMMDD}-{fixed(4):1000}"), op_log_block()],
        caps=make_caps(query=True, get=True, create=True, update=False, delete=False),
        write_rules={
            "apiVersion": "magic.entity-write-rules/v1", "appendOnly": False, "versionField": "version",
            "immutable": ["batchNo"], "calendarDates": ["bizDate"], "audit": audit_rule(),
            "references": [
                {"field": "storeId", "targetField": "status", "allowed": ["active"]},
                {"field": "warehouseId", "targetField": "status", "allowed": ["active"]},
            ],
            "state": {
                "field": "status", "initial": "draft",
                "transitions": [{"from": "draft", "to": "committed"}, {"from": "draft", "to": "cancelled"}],
            },
            "actions": [
                {
                    "key": "commit", "from": "draft", "to": "committed",
                    "timeField": "committedAt", "subjectField": "committedBy",
                    "showName": "过账入库", "description": "期初库存入库（不产生采购额与供应商应付）",
                    "tone": "primary", "priority": 95,
                    "confirm": {"required": True, "title": "确认期初过账", "message": "过账后将增加正品库存并生成不可变期初流水，是否继续？"},
                    "scriptEffect": script_eff(
                        "openingStockBatch.commit",
                        ["accountingPeriod", "openingStockLine", "inventoryBalance", "warehouse"],
                        [
                            {"entity": "inventoryBalance", "operations": ["insert", "update"], "fields": ["balanceKey", "warehouseId", "skuId", "binCode", "onHandGood", "reservedQty", "availableQty", "pendingShipQty", "purchaseInTransit", "transferInTransit", "returnPendingInspect", "defectiveQty", "borrowedInQty", "lentOutQty", "negativeDebtQty", "movingAvgCostCents", "costStatus", "status"]},
                            {"entity": "inventoryLedger", "operations": ["insert"], "fields": ["ledgerNo", "warehouseId", "skuId", "binCode", "bucket", "deltaQty", "balanceBefore", "balanceAfter", "refType", "refCode", "unitCostCents", "bizDate"]},
                            {"entity": "warehouse", "operations": ["adjust"], "fields": ["ledgerSeq"]},
                        ],
                        budget_tier="batch",
                    ),
                },
                {"key": "cancel", "from": "draft", "to": "cancelled", "showName": "作废草稿", "description": "作废未过账期初草稿", "tone": "danger", "priority": 20},
            ],
        },
    ))

    # 17. openingStockLine
    entities.append(make_entity(
        "openingStockLine", "期初库存明细", "期初建账 SKU 明细行（每批 <= 50 行）。",
        [
            id_field(),
            field_def("lineKey", "明细键", "string", constraint="req,max=64"),
            ref_field("batchId", "期初批次", "openingStockBatch", required=True),
            ref_field("skuId", "SKU", "skuItem", required=True),
            field_def("binCode", "货位码", "string", constraint="req,max=32"),
            field_def("qty", "期初数量", "int64", constraint="req,min=1"),
            field_def("unitCostCents", "期初单位成本(分)", "int64", is_ptr=True),
            *audit_fields(),
            version_field(),
        ],
        unique=[{"name": "uq_cl_obl_key", "fields": ["lineKey"]}],
        caps=make_caps(query=True, get=True, create=True, update=False, delete=False),
        write_rules={
            "apiVersion": "magic.entity-write-rules/v1", "appendOnly": False, "versionField": "version",
            "immutable": ["lineKey", "batchId", "skuId"], "audit": audit_rule(),
            "references": [
                {"field": "batchId", "targetField": "status", "allowed": ["draft"]},
                {"field": "skuId", "targetField": "status", "allowed": ["active"]},
            ],
        },
    ))

    # 18. purchaseOrder
    entities.append(make_entity(
        "purchaseOrder", "采购订单", "支持精确 SKU 与混款价格池订货，支持先实物后补价。",
        [
            id_field(),
            field_def("poNo", "采购单号", "string", constraint="req,max=64"),
            ref_field("storeId", "采购门店", "store", required=True),
            ref_field("warehouseId", "收货仓库", "warehouse", required=True),
            ref_field("supplierId", "供应商", "party", required=True),
            field_def("orderType", "单据类型", "string", constraint="req,max=32,in=normal:presale_agg:spot"),
            field_def("paymentTerms", "结算方式", "string", constraint="req,max=32,in=prepaid:pay_on_delivery:monthly:tbd"),
            field_def("bizDate", "业务日期", "string", constraint="req,max=10"),
            field_def("totalAmountCents", "确认总额(分)", "int64"),
            field_def("settledCents", "已核销(分)", "int64"),
            field_def("status", "订单状态", "string", constraint="req,max=32,in=draft:confirmed:closed:cancelled"),
            *action_audit_fields([
                ("confirmedAt", "确认时间", "confirmedBy", "确认人"),
                ("closedAt", "结单时间", "closedBy", "结单人"),
                ("cancelledAt", "取消时间", "cancelledBy", "取消人"),
            ]),
            *audit_fields(),
            version_field(),
        ],
        unique=[{"name": "uq_cl_po_no", "fields": ["poNo"]}],
        blocks=[
            code_gen_block("purchaseOrder", "poNo", "采购单号生成", "PO-{YYYYMMDD}-{fixed(4):1000}"),
            op_log_block(),
            totalizator_block("purchaseOrder", "采购单计数", "单"),
        ],
        caps=make_caps(query=True, get=True, create=True, update=False, delete=False),
        write_rules={
            "apiVersion": "magic.entity-write-rules/v1", "appendOnly": False, "versionField": "version",
            "immutable": ["poNo"], "calendarDates": ["bizDate"], "audit": audit_rule(),
            "references": [
                {"field": "storeId", "targetField": "status", "allowed": ["active"]},
                {"field": "warehouseId", "targetField": "status", "allowed": ["active"]},
                {"field": "supplierId", "targetField": "status", "allowed": ["active"]},
            ],
            "state": {
                "field": "status", "initial": "draft",
                "transitions": [
                    {"from": "draft", "to": "confirmed"},
                    {"from": "confirmed", "to": "closed"},
                    {"from": "draft", "to": "cancelled"},
                    {"from": "confirmed", "to": "cancelled"},
                ],
            },
            "actions": [
                {
                    "key": "confirm", "from": "draft", "to": "confirmed",
                    "timeField": "confirmedAt", "subjectField": "confirmedBy",
                    "showName": "确认订货", "description": "计入采购在途并按已确认进价累加供应商应付",
                    "tone": "primary", "priority": 95,
                    "scriptEffect": script_eff(
                        "purchaseOrder.confirmOrder",
                        ["accountingPeriod", "purchaseLine", "inventoryBalance", "party"],
                        [
                            {"entity": "inventoryBalance", "operations": ["adjust"], "fields": ["purchaseInTransit"]},
                            {"entity": "inventoryLedger", "operations": ["insert"], "fields": ["ledgerNo", "warehouseId", "skuId", "binCode", "bucket", "deltaQty", "balanceBefore", "balanceAfter", "refType", "refCode", "unitCostCents", "bizDate"]},
                            {"entity": "party", "operations": ["adjust"], "fields": ["apBalanceCents"]},
                        ],
                        budget_tier="batch",
                    ),
                },
                {"key": "close", "from": "confirmed", "to": "closed", "timeField": "closedAt", "subjectField": "closedBy", "showName": "手动结单", "description": "完结采购订单", "tone": "default", "priority": 60},
                {"key": "cancel", "fromStates": ["draft", "confirmed"], "to": "cancelled", "timeField": "cancelledAt", "subjectField": "cancelledBy", "showName": "取消采购单", "description": "取消未结采购单", "tone": "danger", "priority": 20},
            ],
        },
    ))

    # 19. purchaseLine
    entities.append(make_entity(
        "purchaseLine", "采购单明细", "支持 exact_sku 与 mixed_price_pool，unitPriceCents 可空支撑先实物后补价。",
        [
            id_field(),
            field_def("lineKey", "明细键", "string", constraint="req,max=64"),
            ref_field("purchaseOrderId", "采购单", "purchaseOrder", required=True),
            field_def("lineMode", "行模式", "string", constraint="req,max=32,in=exact_sku:mixed_price_pool"),
            ref_field("skuId", "SKU", "skuItem"),
            field_def("description", "说明", "string", is_ptr=True, constraint="max=256", lite=False),
            field_def("orderedQty", "订货数量", "int64", constraint="req,min=1"),
            field_def("receivedQty", "已收货数", "int64"),
            field_def("unitPriceCents", "进价(分)", "int64", is_ptr=True),
            field_def("lineAmountCents", "行金额(分)", "int64"),
            field_def("costStatus", "成本核价态", "string", constraint="req,max=32,in=pending:confirmed"),
            *audit_fields(),
            version_field(),
        ],
        unique=[{"name": "uq_cl_pol_key", "fields": ["lineKey"]}],
        caps=make_caps(query=True, get=True, create=True, update=False, delete=False),
        write_rules={
            "apiVersion": "magic.entity-write-rules/v1", "appendOnly": False, "versionField": "version",
            "immutable": ["lineKey", "purchaseOrderId", "lineMode"], "audit": audit_rule(),
            "references": [
                {"field": "purchaseOrderId", "targetField": "status", "allowed": ["draft", "confirmed", "closed"]},
                {"field": "skuId", "targetField": "status", "allowed": ["active"]},
            ],
            "checks": [
                {"key": "received-lte-ordered", "field": "receivedQty", "operator": "lte", "otherField": "orderedQty"},
                {"key": "confirmed-price-required", "field": "unitPriceCents", "operator": "notNull", "when": {"field": "costStatus", "in": ["confirmed"]}},
            ],
            "actions": [
                {
                    "key": "patch-unit-price", "to": "",
                    "showName": "后补进价(策略B)", "description": "更新当期移动加权成本并追加成本差异流水，不回溯历史销售单",
                    "tone": "primary", "priority": 85,
                    "parameters": [
                        {"name": "unitPriceCents", "showName": "核定进价(分)", "type": "int64", "required": True, "min": 1, "max": 100000000, "placeholder": "例如 8500"},
                        {"name": "bizDate", "showName": "补价业务日期", "type": "string", "required": True, "placeholder": "YYYY-MM-DD"},
                    ],
                    "confirm": {"required": True, "title": "确认补录进价", "message": "按策略 B 重算当前库存加权成本并写入当期差异流水，不回溯改写历史销售单。"},
                    "scriptEffect": script_eff(
                        "purchaseLine.patchUnitPrice",
                        ["purchaseOrder", "accountingPeriod", "inventoryBalance"],
                        [
                            {"entity": "purchaseLine", "operations": ["update"], "fields": ["unitPriceCents", "lineAmountCents", "costStatus"]},
                            {"entity": "inventoryBalance", "operations": ["update"], "fields": ["movingAvgCostCents", "costStatus"]},
                            {"entity": "skuCostLedger", "operations": ["insert"], "fields": ["entryNo", "warehouseId", "skuId", "costStatus", "unitCostCents", "movingAvgCostCents", "adjustmentDeltaCents", "refCode", "bizDate"]},
                        ],
                    ),
                }
            ],
        },
    ))

    # 20. receiptBatch
    entities.append(make_entity(
        "receiptBatch", "收货验收批次", "整批先收后分款主单，强守恒（不变量 #2，排除 shortage）。",
        [
            id_field(),
            field_def("batchNo", "收货批号", "string", constraint="req,max=64"),
            ref_field("purchaseOrderId", "采购单", "purchaseOrder", required=True),
            ref_field("storeId", "门店", "store", required=True),
            ref_field("warehouseId", "仓库", "warehouse", required=True),
            field_def("actualArrivedQty", "实到总件数", "int64", constraint="req,min=1"),
            field_def("bizDate", "业务日期", "string", constraint="req,max=10"),
            field_def("status", "分款状态", "string", constraint="req,max=32,in=open:partial:closed"),
            *action_audit_fields([("allocatedAt", "分款时间", "allocatedBy", "分款人"), ("closedAt", "结批时间", "closedBy", "结批人")]),
            *audit_fields(),
            version_field(),
        ],
        unique=[{"name": "uq_cl_rb_no", "fields": ["batchNo"]}],
        blocks=[
            code_gen_block("receiptBatch", "batchNo", "收货批号生成", "RB-{YYYYMMDD}-{fixed(4):1000}"),
            todo_block(
                "收货待分款待办", "status", ["open", "partial"], ["closed"],
                "待分款收货批：{batchNo}", "批次 {batchNo}（实到 {actualArrivedQty} 件）尚未完成全部分款结批。",
                "/receipts", "warehouse-keeper",
            ),
            op_log_block(),
        ],
        caps=make_caps(query=True, get=True, create=True, update=False, delete=False),
        write_rules={
            "apiVersion": "magic.entity-write-rules/v1", "appendOnly": False, "versionField": "version",
            "immutable": ["batchNo"], "calendarDates": ["bizDate"], "audit": audit_rule(),
            "references": [
                {"field": "purchaseOrderId", "targetField": "status", "allowed": ["confirmed"]},
                {"field": "storeId", "targetField": "status", "allowed": ["active"]},
                {"field": "warehouseId", "targetField": "status", "allowed": ["active"]},
            ],
            "assertions": [
                {"key": "po-store", "left": ["purchaseOrderId", "storeId"], "right": ["storeId"]},
                {"key": "po-warehouse", "left": ["purchaseOrderId", "warehouseId"], "right": ["warehouseId"]},
            ],
            "state": {
                "field": "status", "initial": "open",
                "transitions": [{"from": "open", "to": "partial"}, {"from": "open", "to": "closed"}, {"from": "partial", "to": "closed"}],
            },
            "actions": [
                {
                    "key": "allocate", "to": "",
                    "showName": "提交分款入库", "description": "直接脚本动作：校验分款守恒并将新增正品/残次过账入库（防重复）",
                    "tone": "primary", "priority": 95,
                    "scriptEffect": script_eff(
                        "receiptBatch.commitAllocation",
                        ["accountingPeriod", "receiptAllocation", "inventoryBalance", "warehouse", "purchaseLine"],
                        [
                            {"entity": "receiptAllocation", "operations": ["update"], "fields": ["stockedApplied"]},
                            {"entity": "inventoryBalance", "operations": ["insert", "update"], "fields": ["balanceKey", "warehouseId", "skuId", "binCode", "onHandGood", "reservedQty", "availableQty", "pendingShipQty", "purchaseInTransit", "transferInTransit", "returnPendingInspect", "defectiveQty", "borrowedInQty", "lentOutQty", "negativeDebtQty", "movingAvgCostCents", "costStatus", "status"]},
                            {"entity": "inventoryLedger", "operations": ["insert"], "fields": ["ledgerNo", "warehouseId", "skuId", "binCode", "bucket", "deltaQty", "balanceBefore", "balanceAfter", "refType", "refCode", "unitCostCents", "bizDate"]},
                            {"entity": "skuCostLedger", "operations": ["insert"], "fields": ["entryNo", "warehouseId", "skuId", "costStatus", "unitCostCents", "movingAvgCostCents", "adjustmentDeltaCents", "refCode", "bizDate"]},
                            {"entity": "warehouse", "operations": ["adjust"], "fields": ["ledgerSeq"]},
                        ],
                        budget_tier="batch",
                    ),
                },
                {
                    "key": "close-batch", "fromStates": ["open", "partial"], "to": "closed",
                    "timeField": "closedAt", "subjectField": "closedBy",
                    "showName": "完结收货批", "description": "校验零待分款后结批",
                    "tone": "default", "priority": 70,
                    "scriptEffect": script_eff(
                        "receiptBatch.commitAllocation",
                        ["accountingPeriod", "receiptAllocation", "inventoryBalance", "warehouse", "purchaseLine"],
                        [
                            {"entity": "receiptAllocation", "operations": ["update"], "fields": ["stockedApplied"]},
                            {"entity": "inventoryBalance", "operations": ["insert", "update"], "fields": ["balanceKey", "warehouseId", "skuId", "binCode", "onHandGood", "reservedQty", "availableQty", "pendingShipQty", "purchaseInTransit", "transferInTransit", "returnPendingInspect", "defectiveQty", "borrowedInQty", "lentOutQty", "negativeDebtQty", "movingAvgCostCents", "costStatus", "status"]},
                            {"entity": "inventoryLedger", "operations": ["insert"], "fields": ["ledgerNo", "warehouseId", "skuId", "binCode", "bucket", "deltaQty", "balanceBefore", "balanceAfter", "refType", "refCode", "unitCostCents", "bizDate"]},
                            {"entity": "skuCostLedger", "operations": ["insert"], "fields": ["entryNo", "warehouseId", "skuId", "costStatus", "unitCostCents", "movingAvgCostCents", "adjustmentDeltaCents", "refCode", "bizDate"]},
                            {"entity": "warehouse", "operations": ["adjust"], "fields": ["ledgerSeq"]},
                        ],
                        budget_tier="batch",
                    ),
                },
            ],
        },
    ))

    # 21. receiptAllocation
    entities.append(make_entity(
        "receiptAllocation", "整批分款明细", "记录未分款/待补码/良品入库/残次/少发/错发/多发；stockedApplied 防重复累加。",
        [
            id_field(),
            field_def("allocKey", "分款键", "string", constraint="req,max=64"),
            ref_field("receiptBatchId", "收货批次", "receiptBatch", required=True),
            ref_field("purchaseLineId", "采购行", "purchaseLine"),
            ref_field("spuId", "款式", "spuStyle"),
            ref_field("skuId", "SKU", "skuItem"),
            field_def("allocStatus", "分款态", "string", constraint="req,max=32,in=unclassified:style_only_pending_size:good_stocked:defective:shortage:wrong_item:overage"),
            field_def("qty", "数量", "int64", constraint="req,min=1"),
            field_def("unitCostCents", "单位成本(分)", "int64", is_ptr=True),
            field_def("stockedApplied", "已入账", "boolean"),
            *audit_fields(),
            version_field(),
        ],
        unique=[{"name": "uq_cl_ra_key", "fields": ["allocKey"]}],
        caps=make_caps(query=True, get=True, create=True, update=False, delete=False),
        write_rules={
            "apiVersion": "magic.entity-write-rules/v1", "appendOnly": False, "versionField": "version",
            "immutable": ["allocKey", "receiptBatchId", "purchaseLineId"], "audit": audit_rule(),
            "references": [
                {"field": "spuId", "targetField": "status", "allowed": ["active"]},
                {"field": "skuId", "targetField": "status", "allowed": ["active"]},
            ],
            "assertions": [
                {"key": "sku-spu", "left": ["skuId", "spuId"], "right": ["spuId"], "when": {"field": "skuId", "present": True}},
            ],
        },
    ))

    # 22. skuCostLedger (appendOnly)
    entities.append(make_entity(
        "skuCostLedger", "SKU 成本台账", "纯追加（appendOnly）；未核进价标 pending，禁止输出 0 成本虚假毛利。",
        [
            id_field(),
            field_def("entryNo", "台账编号", "string", constraint="req,max=96"),
            ref_field("warehouseId", "仓库", "warehouse", required=True),
            ref_field("skuId", "SKU", "skuItem", required=True),
            field_def("costStatus", "成本状态", "string", constraint="req,max=32,in=pending:confirmed"),
            field_def("unitCostCents", "批次单价(分)", "int64"),
            field_def("movingAvgCostCents", "移动加权价(分)", "int64"),
            field_def("adjustmentDeltaCents", "差异调整额(分)", "int64"),
            field_def("refCode", "关联单号", "string", constraint="req,max=96"),
            field_def("bizDate", "业务日期", "string", constraint="req,max=10"),
            *audit_fields(include_update=False),
            version_field(),
        ],
        unique=[{"name": "uq_cl_cost_no", "fields": ["entryNo"]}],
        caps=make_caps(query=True, get=True, create=False, update=False, delete=False),
        write_rules={
            "apiVersion": "magic.entity-write-rules/v1", "appendOnly": True, "versionField": "version",
            "immutable": ["entryNo"], "calendarDates": ["bizDate"], "audit": audit_rule(include_update=False),
        },
    ))

    # 23. salesOrder
    entities.append(make_entity(
        "salesOrder", "销售订单", "draft/parked 不占库存；confirm 按门店策略占货并分摊整单优惠；地址字段快照扁平化。",
        [
            id_field(),
            field_def("soNo", "销售单号", "string", constraint="req,max=64"),
            ref_field("storeId", "门店", "store", required=True),
            ref_field("warehouseId", "履约仓", "warehouse", required=True),
            ref_field("customerId", "客户", "party", required=True),
            field_def("orderSource", "订单来源", "string", constraint="req,max=32,in=pos:wechat_import:voice:b2b"),
            field_def("splitShipPolicy", "拆包策略", "string", constraint="req,max=32,in=wait_all:ship_ready:ask_first"),
            field_def("bizDate", "业务日期", "string", constraint="req,max=10"),
            field_def("grossAmountCents", "折前总额(分)", "int64"),
            field_def("headerDiscountCents", "整单优惠(分)", "int64"),
            field_def("settledCents", "已核销(分)", "int64"),
            field_def("shipContactName", "收货人快照", "string", is_ptr=True, constraint="max=64", lite=False),
            field_def("shipPhone", "收货电话快照", "string", is_ptr=True, constraint="max=32", lite=False),
            field_def("shipFullAddress", "收货地址快照", "string", is_ptr=True, constraint="max=512", lite=False),
            field_def("shipNote", "发货备注", "string", is_ptr=True, constraint="max=256", lite=False),
            field_def("status", "订单状态", "string", constraint="req,max=32,in=draft:parked:confirmed:partial_shipped:shipped:completed:cancelled"),
            *action_audit_fields([
                ("confirmedAt", "确认时间", "confirmedBy", "确认人"),
                ("cancelledAt", "取消时间", "cancelledBy", "取消人"),
                ("completedAt", "完成时间", "completedBy", "完成人"),
            ]),
            *audit_fields(),
            version_field(),
        ],
        unique=[{"name": "uq_cl_so_no", "fields": ["soNo"]}],
        blocks=[
            code_gen_block("salesOrder", "soNo", "销售单号生成", "SO-{YYYYMMDD}-{fixed(4):1000}"),
            op_log_block(),
            totalizator_block("salesOrder", "销售单计数", "单"),
        ],
        caps=make_caps(query=True, get=True, create=True, update=False, delete=False),
        write_rules={
            "apiVersion": "magic.entity-write-rules/v1", "appendOnly": False, "versionField": "version",
            "immutable": ["soNo"], "calendarDates": ["bizDate"], "audit": audit_rule(),
            "references": [
                {"field": "storeId", "targetField": "status", "allowed": ["active"]},
                {"field": "warehouseId", "targetField": "status", "allowed": ["active"]},
                {"field": "customerId", "targetField": "status", "allowed": ["active"]},
            ],
            "state": {
                "field": "status", "initial": "draft",
                "transitions": [
                    {"from": "draft", "to": "parked"},
                    {"from": "parked", "to": "draft"},
                    {"from": "draft", "to": "confirmed"},
                    {"from": "parked", "to": "confirmed"},
                    {"from": "confirmed", "to": "partial_shipped"},
                    {"from": "confirmed", "to": "shipped"},
                    {"from": "partial_shipped", "to": "shipped"},
                    {"from": "shipped", "to": "completed"},
                    {"from": "draft", "to": "cancelled"},
                    {"from": "parked", "to": "cancelled"},
                    {"from": "confirmed", "to": "cancelled"},
                ],
            },
            "actions": [
                {
                    "key": "preview-quote", "to": "",
                    "showName": "预检报价与缺口", "description": "批零隔离带价、优惠分摊与可用库存缺口试算（只读）",
                    "tone": "default", "priority": 85,
                    "scriptEffect": script_eff(
                        "salesOrder.previewQuote",
                        ["salesLine", "party", "storePolicy", "priceBook", "partyPriceMemory", "inventoryBalance"],
                        [],
                        budget_tier="batch",
                    ),
                },
                {"key": "park", "from": "draft", "to": "parked", "showName": "挂单", "description": "挂起草稿（不占库存）", "tone": "default", "priority": 50},
                {
                    "key": "confirm", "fromStates": ["draft", "parked"], "to": "confirmed",
                    "timeField": "confirmedAt", "subjectField": "confirmedBy",
                    "showName": "确认开单占货", "description": "校验账期与负库存策略，原子占货、分摊净额并更新记忆价",
                    "tone": "primary", "priority": 100,
                    "scriptEffect": script_eff(
                        "salesOrder.reserveOrRelease",
                        ["accountingPeriod", "storePolicy", "salesLine", "inventoryBalance", "warehouse", "party", "partyPriceMemory"],
                        [
                            {"entity": "salesLine", "operations": ["update"], "fields": ["allocatedNetCents", "unitCostSnapshotCents", "negativeStockFlag"]},
                            {"entity": "inventoryBalance", "operations": ["update"], "fields": ["reservedQty", "pendingShipQty", "availableQty", "negativeDebtQty", "status"]},
                            {"entity": "inventoryLedger", "operations": ["insert"], "fields": ["ledgerNo", "warehouseId", "skuId", "binCode", "bucket", "deltaQty", "balanceBefore", "balanceAfter", "refType", "refCode", "unitCostCents", "bizDate"]},
                            {"entity": "partyPriceMemory", "operations": ["insert", "update"], "fields": ["memoryKey", "partyId", "skuId", "lastUnitPriceCents", "lastOrderCode"]},
                            {"entity": "party", "operations": ["adjust"], "fields": ["arBalanceCents"]},
                            {"entity": "warehouse", "operations": ["adjust"], "fields": ["ledgerSeq"]},
                        ],
                        budget_tier="batch",
                    ),
                },
                {"key": "mark-partial-shipped", "from": "confirmed", "to": "partial_shipped", "showName": "标记部分发货", "description": "由出库发货动作级联标记为部分发货", "tone": "default", "priority": 65},
                {"key": "mark-shipped", "fromStates": ["confirmed", "partial_shipped"], "to": "shipped", "showName": "标记全部发货", "description": "由出库发货动作级联标记为全部发货", "tone": "primary", "priority": 68},
                {"key": "complete", "from": "shipped", "to": "completed", "timeField": "completedAt", "subjectField": "completedBy", "showName": "完结订单", "description": "全发完结归档", "tone": "primary", "priority": 70},
                {
                    "key": "cancel", "fromStates": ["draft", "parked", "confirmed"], "to": "cancelled",
                    "timeField": "cancelledAt", "subjectField": "cancelledBy",
                    "showName": "取消订单", "description": "草稿/挂单零库存变动，已确认单原子释放占用与应收",
                    "tone": "danger", "priority": 20,
                    "confirm": {"required": True, "title": "确认取消订单", "message": "若订单已占货，取消将原子释放占用库存与应收余额。"},
                    "scriptEffect": script_eff(
                        "salesOrder.reserveOrRelease",
                        ["accountingPeriod", "storePolicy", "salesLine", "inventoryBalance", "warehouse", "party", "partyPriceMemory"],
                        [
                            {"entity": "salesLine", "operations": ["update"], "fields": ["cancelledQty", "allocatedNetCents", "unitCostSnapshotCents", "negativeStockFlag"]},
                            {"entity": "inventoryBalance", "operations": ["update"], "fields": ["reservedQty", "pendingShipQty", "availableQty", "negativeDebtQty", "status"]},
                            {"entity": "inventoryLedger", "operations": ["insert"], "fields": ["ledgerNo", "warehouseId", "skuId", "binCode", "bucket", "deltaQty", "balanceBefore", "balanceAfter", "refType", "refCode", "unitCostCents", "bizDate"]},
                            {"entity": "partyPriceMemory", "operations": ["insert", "update"], "fields": ["memoryKey", "partyId", "skuId", "lastUnitPriceCents", "lastOrderCode"]},
                            {"entity": "party", "operations": ["adjust"], "fields": ["arBalanceCents"]},
                            {"entity": "warehouse", "operations": ["adjust"], "fields": ["ledgerSeq"]},
                        ],
                        budget_tier="batch",
                    ),
                },
            ],
        },
    ))

    # 24. salesLine (computed lineSubtotalCents)
    entities.append(make_entity(
        "salesLine", "销售订单明细", "allocatedNetCents 作为售后退换唯一成交依据；lineSubtotalCents 由服务端自动计算。",
        [
            id_field(),
            field_def("lineKey", "明细键", "string", constraint="req,max=64"),
            ref_field("salesOrderId", "销售单", "salesOrder", required=True),
            ref_field("skuId", "SKU", "skuItem", required=True),
            field_def("qty", "数量", "int64", constraint="req,min=1"),
            field_def("shippedQty", "已发货数", "int64"),
            field_def("cancelledQty", "已取消数", "int64"),
            field_def("returnedQty", "已退货数", "int64"),
            field_def("listPriceCents", "标价(分)", "int64"),
            field_def("dealPriceCents", "成交单价(分)", "int64"),
            field_def("lineSubtotalCents", "折前小计(分)", "int64", description="服务端 computed 自动计算"),
            field_def("allocatedNetCents", "分摊净额(分)", "int64"),
            field_def("unitCostSnapshotCents", "出库成本快照(分)", "int64", lite=False),
            field_def("isGift", "赠品", "boolean"),
            field_def("isDropship", "一件代发", "boolean"),
            field_def("negativeStockFlag", "负库存成交标记", "boolean"),
            *audit_fields(),
            version_field(),
        ],
        unique=[{"name": "uq_cl_sl_key", "fields": ["lineKey"]}],
        caps=make_caps(query=True, get=True, create=True, update=False, delete=False),
        write_rules={
            "apiVersion": "magic.entity-write-rules/v1", "appendOnly": False, "versionField": "version",
            "immutable": ["lineKey", "salesOrderId", "skuId"], "audit": audit_rule(),
            "references": [
                {"field": "skuId", "targetField": "status", "allowed": ["active"]},
            ],
            "checks": [
                {"key": "shipped-lte-qty", "field": "shippedQty", "operator": "lte", "otherField": "qty"},
                {"key": "cancelled-lte-qty", "field": "cancelledQty", "operator": "lte", "otherField": "qty"},
                {"key": "returned-lte-shipped", "field": "returnedQty", "operator": "lte", "otherField": "shippedQty"},
            ],
            "computed": [
                {"targetField": "lineSubtotalCents", "op": "mul", "leftField": "qty", "rightField": "dealPriceCents", "scale": 0}
            ],
        },
    ))

    # 25. shipment
    entities.append(make_entity(
        "shipment", "出库包裹单", "天然支持一单多包（拆包）与多单合包，发货成功同事务生成不可变打印快照。",
        [
            id_field(),
            field_def("shipmentNo", "包裹单号", "string", constraint="req,max=64"),
            ref_field("storeId", "门店", "store", required=True),
            ref_field("warehouseId", "发货仓", "warehouse", required=True),
            field_def("carrier", "物流承运商", "string", is_ptr=True, constraint="max=64"),
            field_def("trackingNo", "运单号", "string", is_ptr=True, constraint="max=64"),
            field_def("estFreightCents", "预估运费(分)", "int64"),
            field_def("actualFreightCents", "实付运费(分)", "int64"),
            field_def("freightPayer", "运费承担", "string", constraint="req,max=32,in=seller:buyer:cod"),
            field_def("isDropship", "一件代发", "boolean"),
            field_def("bizDate", "业务日期", "string", constraint="req,max=10"),
            field_def("status", "包裹状态", "string", constraint="req,max=32,in=picking:packed:dispatched:signed"),
            *action_audit_fields([("dispatchedAt", "出库时间", "dispatchedBy", "出库人"), ("signedAt", "签收时间", "signedBy", "签收人")]),
            *audit_fields(),
            version_field(),
        ],
        unique=[{"name": "uq_cl_shp_no", "fields": ["shipmentNo"]}],
        blocks=[code_gen_block("shipment", "shipmentNo", "包裹单号生成", "SHP-{YYYYMMDD}-{fixed(4):1000}"), op_log_block()],
        caps=make_caps(query=True, get=True, create=True, update=False, delete=False),
        write_rules={
            "apiVersion": "magic.entity-write-rules/v1", "appendOnly": False, "versionField": "version",
            "immutable": ["shipmentNo"], "calendarDates": ["bizDate"], "audit": audit_rule(),
            "references": [
                {"field": "storeId", "targetField": "status", "allowed": ["active"]},
                {"field": "warehouseId", "targetField": "status", "allowed": ["active"]},
            ],
            "state": {
                "field": "status", "initial": "picking",
                "transitions": [{"from": "picking", "to": "packed"}, {"from": "packed", "to": "dispatched"}, {"from": "dispatched", "to": "signed"}],
            },
            "actions": [
                {"key": "pack", "from": "picking", "to": "packed", "showName": "打包完成", "description": "确认拣货打包完成", "tone": "default", "priority": 75},
                {
                    "key": "dispatch", "from": "packed", "to": "dispatched",
                    "timeField": "dispatchedAt", "subjectField": "dispatchedBy",
                    "showName": "出库发货", "description": "原子扣减实存与占用并签发不可变打印快照",
                    "tone": "primary", "priority": 100,
                    "scriptEffect": script_eff(
                        "shipment.dispatch",
                        ["accountingPeriod", "shipmentItem", "salesLine", "salesOrder", "inventoryBalance", "warehouse"],
                        [
                            {"entity": "salesLine", "operations": ["update"], "fields": ["shippedQty"]},
                            {"entity": "salesOrder", "operations": ["action"], "actions": ["mark-partial-shipped", "mark-shipped"]},
                            {"entity": "inventoryBalance", "operations": ["update"], "fields": ["onHandGood", "reservedQty", "pendingShipQty", "availableQty", "negativeDebtQty", "status"]},
                            {"entity": "inventoryLedger", "operations": ["insert"], "fields": ["ledgerNo", "warehouseId", "skuId", "binCode", "bucket", "deltaQty", "balanceBefore", "balanceAfter", "refType", "refCode", "unitCostCents", "bizDate"]},
                            {"entity": "warehouse", "operations": ["adjust"], "fields": ["ledgerSeq"]},
                            {"entity": "printSnapshot", "operations": ["insert"], "fields": ["snapshotNo", "refType", "refCode", "templateType", "payloadText"]},
                        ],
                        budget_tier="batch",
                    ),
                },
                {"key": "sign", "from": "dispatched", "to": "signed", "timeField": "signedAt", "subjectField": "signedBy", "showName": "确认签收", "description": "标记客户签收", "tone": "primary", "priority": 80},
            ],
        },
    ))

    # 26. shipmentItem
    entities.append(make_entity(
        "shipmentItem", "包裹内件明细", "关联销售明细行与本包实发件数。",
        [
            id_field(),
            field_def("itemKey", "内件键", "string", constraint="req,max=64"),
            ref_field("shipmentId", "包裹", "shipment", required=True),
            ref_field("salesLineId", "销售明细", "salesLine", required=True),
            field_def("qty", "本包数量", "int64", constraint="req,min=1"),
            *audit_fields(),
            version_field(),
        ],
        unique=[{"name": "uq_cl_shpi_key", "fields": ["itemKey"]}],
        caps=make_caps(query=True, get=True, create=True, update=False, delete=False),
        write_rules={
            "apiVersion": "magic.entity-write-rules/v1", "appendOnly": False, "versionField": "version",
            "immutable": ["itemKey", "shipmentId", "salesLineId"], "audit": audit_rule(),
            "references": [
                {"field": "shipmentId", "targetField": "status", "allowed": ["picking", "packed"]},
            ],
        },
    ))

    # 27. afterSalesOrder (goods/finance decoupled)
    entities.append(make_entity(
        "afterSalesOrder", "售后退换单", "货态与款态彻底解耦：退货申请不回库，同价换货内部抵扣零现金虚增，仅退款不动库存。",
        [
            id_field(),
            field_def("asNo", "售后单号", "string", constraint="req,max=64"),
            ref_field("storeId", "门店", "store", required=True),
            ref_field("warehouseId", "退回仓", "warehouse", required=True),
            ref_field("originSalesOrderId", "原销售单", "salesOrder", required=True),
            field_def("afterSalesType", "售后类型", "string", constraint="req,max=32,in=cancel_unshipped:return_goods:exchange:refund_only_allowance"),
            field_def("bizDate", "业务日期", "string", constraint="req,max=10"),
            field_def("goodsStatus", "货态", "string", constraint="req,max=32,in=requested:awaiting_return:inspected:not_required:closed"),
            field_def("financeStatus", "款态", "string", constraint="req,max=32,in=unsettled:partial_settled:settled"),
            field_def("internalOffsetCents", "同价换货抵扣(分)", "int64"),
            field_def("refundDueCents", "应退净额(分)", "int64"),
            field_def("refundPaidCents", "实退金额(分)", "int64"),
            field_def("requireReceiveFirst", "须先收货后退款", "boolean"),
            *action_audit_fields([("inspectedAt", "验货时间", "inspectedBy", "验货人"), ("closedAt", "结单时间", "closedBy", "结单人")]),
            *audit_fields(),
            version_field(),
        ],
        unique=[{"name": "uq_cl_as_no", "fields": ["asNo"]}],
        blocks=[
            code_gen_block("afterSalesOrder", "asNo", "售后单号生成", "AS-{YYYYMMDD}-{fixed(4):1000}"),
            todo_block(
                "售后待验货待办", "goodsStatus", ["requested", "awaiting_return"], ["inspected", "not_required", "closed"],
                "待验货售后单：{asNo}", "售后单 {asNo}（类型 {afterSalesType}）等待验货处置。",
                "/after-sales", "warehouse-keeper",
            ),
            op_log_block(),
        ],
        caps=make_caps(query=True, get=True, create=True, update=False, delete=False),
        write_rules={
            "apiVersion": "magic.entity-write-rules/v1", "appendOnly": False, "versionField": "version",
            "immutable": ["asNo"], "calendarDates": ["bizDate"], "audit": audit_rule(),
            "references": [
                {"field": "storeId", "targetField": "status", "allowed": ["active"]},
                {"field": "warehouseId", "targetField": "status", "allowed": ["active"]},
                {"field": "originSalesOrderId", "targetField": "status", "allowed": ["confirmed", "partial_shipped", "shipped", "completed"]},
            ],
            "assertions": [
                {"key": "so-store", "left": ["originSalesOrderId", "storeId"], "right": ["storeId"]},
                {"key": "so-warehouse", "left": ["originSalesOrderId", "warehouseId"], "right": ["warehouseId"]},
            ],
            "checks": [
                {"key": "paid-lte-due", "field": "refundPaidCents", "operator": "lte", "otherField": "refundDueCents"},
            ],
            "state": {
                "field": "goodsStatus", "initial": "requested",
                "transitions": [
                    {"from": "requested", "to": "awaiting_return"},
                    {"from": "requested", "to": "inspected"},
                    {"from": "awaiting_return", "to": "inspected"},
                    {"from": "requested", "to": "not_required"},
                    {"from": "inspected", "to": "closed"},
                    {"from": "not_required", "to": "closed"},
                ],
            },
            "actions": [
                {"key": "await-return", "from": "requested", "to": "awaiting_return", "showName": "同意寄回", "description": "进入待寄回状态（不加库存）", "tone": "default", "priority": 80},
                {
                    "key": "inspect-goods", "fromStates": ["requested", "awaiting_return"], "to": "inspected",
                    "timeField": "inspectedAt", "subjectField": "inspectedBy",
                    "showName": "验货核账", "description": "退货完好入正品/残次隔离，换货内部抵扣，仅退款零库存变更",
                    "tone": "primary", "priority": 100,
                    "scriptEffect": script_eff(
                        "afterSalesOrder.inspectGoods",
                        ["accountingPeriod", "storePolicy", "afterSaleLine", "salesLine", "inventoryBalance", "warehouse"],
                        [
                            {"entity": "afterSalesOrder", "operations": ["update"], "fields": ["internalOffsetCents", "refundDueCents"]},
                            {"entity": "salesLine", "operations": ["update"], "fields": ["returnedQty"]},
                            {"entity": "inventoryBalance", "operations": ["update"], "fields": ["onHandGood", "reservedQty", "pendingShipQty", "availableQty", "negativeDebtQty", "defectiveQty", "status"]},
                            {"entity": "inventoryLedger", "operations": ["insert"], "fields": ["ledgerNo", "warehouseId", "skuId", "binCode", "bucket", "deltaQty", "balanceBefore", "balanceAfter", "refType", "refCode", "unitCostCents", "bizDate"]},
                            {"entity": "warehouse", "operations": ["adjust"], "fields": ["ledgerSeq"]},
                        ],
                        budget_tier="batch",
                    ),
                },
                {"key": "close", "fromStates": ["inspected", "not_required"], "to": "closed", "timeField": "closedAt", "subjectField": "closedBy", "showName": "完结售后", "description": "关闭售后单", "tone": "default", "priority": 50},
            ],
        },
    ))

    # 28. afterSaleLine (computed lineRefundCents)
    entities.append(make_entity(
        "afterSaleLine", "售后退换明细", "拆分 return_in 与 exchange_out 行；lineRefundCents 由服务端自动计算。",
        [
            id_field(),
            field_def("lineKey", "明细键", "string", constraint="req,max=64"),
            ref_field("afterSalesOrderId", "售后单", "afterSalesOrder", required=True),
            field_def("direction", "方向", "string", constraint="req,max=32,in=return_in:exchange_out"),
            ref_field("originSalesLineId", "原销售明细", "salesLine"),
            ref_field("skuId", "SKU", "skuItem", required=True),
            field_def("qty", "数量", "int64", constraint="req,min=1"),
            field_def("unitRefundCents", "退换单价(分)", "int64"),
            field_def("lineRefundCents", "行退换额(分)", "int64", description="服务端 computed 自动计算"),
            field_def("inspectCondition", "验货成色", "string", constraint="req,max=32,in=pending:good:defective"),
            *audit_fields(),
            version_field(),
        ],
        unique=[{"name": "uq_cl_asl_key", "fields": ["lineKey"]}],
        caps=make_caps(query=True, get=True, create=True, update=False, delete=False),
        write_rules={
            "apiVersion": "magic.entity-write-rules/v1", "appendOnly": False, "versionField": "version",
            "immutable": ["lineKey", "afterSalesOrderId", "direction", "skuId"], "audit": audit_rule(),
            "references": [
                {"field": "afterSalesOrderId", "targetField": "goodsStatus", "allowed": ["requested", "awaiting_return"]},
                {"field": "skuId", "targetField": "status", "allowed": ["active"]},
            ],
            "assertions": [
                {"key": "origin-line-sku", "left": ["originSalesLineId", "skuId"], "right": ["skuId"], "when": {"field": "originSalesLineId", "present": True}},
            ],
            "computed": [
                {"targetField": "lineRefundCents", "op": "mul", "leftField": "qty", "rightField": "unitRefundCents", "scale": 0}
            ],
        },
    ))

    # 29. paymentVoucher (no inventory access!)
    entities.append(make_entity(
        "paymentVoucher", "人工收付款凭证", "货款严格独立（绝不触碰库存）；红冲走反向冲销行严禁删除。",
        [
            id_field(),
            field_def("voucherNo", "凭证号", "string", constraint="req,max=64"),
            ref_field("storeId", "门店", "store", required=True),
            ref_field("partyId", "往来方", "party", required=True),
            field_def("direction", "收付方向", "string", constraint="req,max=32,in=in_receipt:out_payment:refund_out:refund_in"),
            field_def("channel", "支付渠道", "string", constraint="req,max=32,in=wechat:alipay:bank:cash:balance_offset"),
            field_def("amountCents", "凭证金额(分)", "int64", constraint="min=0"),
            field_def("unallocatedCents", "未分配额(分)", "int64"),
            field_def("bizDate", "业务日期", "string", constraint="req,max=10"),
            field_def("evidenceUri", "受管凭证文件引用", "string", is_ptr=True, constraint="max=512", lite=False, description="magicFile 受管 bound_ 文件引用（支持图片与 PDF）"),
            field_def("externalPayRef", "外部支付流水号(预留 PAY-04)", "string", is_ptr=True, constraint="max=128", lite=False),
            field_def("status", "状态", "string", constraint="req,max=32,in=draft:confirmed:reversed"),
            *action_audit_fields([("confirmedAt", "确认时间", "confirmedBy", "确认人"), ("reversedAt", "红冲时间", "reversedBy", "红冲人")]),
            *audit_fields(),
            version_field(),
        ],
        unique=[{"name": "uq_cl_pay_no", "fields": ["voucherNo"]}],
        blocks=[code_gen_block("paymentVoucher", "voucherNo", "凭证号生成", "PAY-{YYYYMMDD}-{fixed(4):1000}"), op_log_block()],
        caps=make_caps(query=True, get=True, create=True, update=False, delete=False),
        write_rules={
            "apiVersion": "magic.entity-write-rules/v1", "appendOnly": False, "versionField": "version",
            "immutable": ["voucherNo"], "calendarDates": ["bizDate"], "audit": audit_rule(),
            "fileRefs": [
                {"field": "evidenceUri", "maxBytes": 10485760, "allowedContentTypes": ["image/jpeg", "image/png", "image/webp", "application/pdf"]},
            ],
            "references": [
                {"field": "storeId", "targetField": "status", "allowed": ["active"]},
                {"field": "partyId", "targetField": "status", "allowed": ["active"]},
            ],
            "checks": [
                {"key": "unallocated-lte-amount", "field": "unallocatedCents", "operator": "lte", "otherField": "amountCents"},
            ],
            "state": {
                "field": "status", "initial": "draft",
                "transitions": [{"from": "draft", "to": "confirmed"}, {"from": "confirmed", "to": "reversed"}],
            },
            "actions": [
                {
                    "key": "confirm", "from": "draft", "to": "confirmed",
                    "timeField": "confirmedAt", "subjectField": "confirmedBy",
                    "showName": "确认核销", "description": "确认人工收付款并核销往来单据（不动库存）",
                    "tone": "primary", "priority": 95,
                    "scriptEffect": script_eff(
                        "paymentVoucher.settleOrReverse",
                        ["accountingPeriod", "arApSettlement", "party", "salesOrder", "purchaseOrder", "afterSalesOrder"],
                        [
                            {"entity": "arApSettlement", "operations": ["update"], "fields": ["applied"]},
                            {"entity": "salesOrder", "operations": ["update"], "fields": ["settledCents"]},
                            {"entity": "purchaseOrder", "operations": ["update"], "fields": ["settledCents"]},
                            {"entity": "afterSalesOrder", "operations": ["update"], "fields": ["refundPaidCents", "financeStatus"]},
                            {"entity": "party", "operations": ["adjust"], "fields": ["arBalanceCents", "apBalanceCents"]},
                            {"entity": "paymentVoucher", "operations": ["update"], "fields": ["unallocatedCents"]},
                        ],
                        budget_tier="batch",
                    ),
                },
                {
                    "key": "reverse", "from": "confirmed", "to": "reversed",
                    "timeField": "reversedAt", "subjectField": "reversedBy",
                    "showName": "红字冲销", "description": "生成反向负数冲销行并恢复原单未结余额（严禁删除）",
                    "tone": "danger", "priority": 20,
                    "confirm": {"required": True, "title": "确认红字冲销", "message": "将追加反向负数核销行并恢复原单未结余额，不会删除历史记录。"},
                    "scriptEffect": script_eff(
                        "paymentVoucher.settleOrReverse",
                        ["accountingPeriod", "arApSettlement", "party", "salesOrder", "purchaseOrder", "afterSalesOrder"],
                        [
                            {"entity": "arApSettlement", "operations": ["insert"], "fields": ["settlementNo", "voucherId", "targetType", "salesOrderId", "purchaseOrderId", "afterSalesOrderId", "settledCents", "isInternalOffset", "isReversal", "applied", "bizDate"]},
                            {"entity": "salesOrder", "operations": ["update"], "fields": ["settledCents"]},
                            {"entity": "purchaseOrder", "operations": ["update"], "fields": ["settledCents"]},
                            {"entity": "afterSalesOrder", "operations": ["update"], "fields": ["refundPaidCents", "financeStatus"]},
                            {"entity": "party", "operations": ["adjust"], "fields": ["arBalanceCents", "apBalanceCents"]},
                        ],
                        budget_tier="batch",
                    ),
                },
            ],
        },
    ))

    # 30. arApSettlement
    entities.append(make_entity(
        "arApSettlement", "往来核销明细", "强引用关联销售/采购/售后单据，红冲以负数反向行呈现。",
        [
            id_field(),
            field_def("settlementNo", "核销单号", "string", constraint="req,max=96"),
            ref_field("voucherId", "收付款凭证", "paymentVoucher", required=True),
            field_def("targetType", "核销目标类型", "string", constraint="req,max=32,in=opening_balance:purchase_order:sales_order:after_sales"),
            ref_field("salesOrderId", "销售单", "salesOrder"),
            ref_field("purchaseOrderId", "采购单", "purchaseOrder"),
            ref_field("afterSalesOrderId", "售后单", "afterSalesOrder"),
            field_def("settledCents", "核销金额(分)", "int64"),
            field_def("isInternalOffset", "内部抵扣", "boolean"),
            field_def("isReversal", "红冲反向行", "boolean"),
            field_def("applied", "已过账", "boolean"),
            field_def("bizDate", "业务日期", "string", constraint="req,max=10"),
            *audit_fields(),
            version_field(),
        ],
        unique=[{"name": "uq_cl_stl_no", "fields": ["settlementNo"]}],
        caps=make_caps(query=True, get=True, create=True, update=False, delete=False),
        write_rules={
            "apiVersion": "magic.entity-write-rules/v1", "appendOnly": False, "versionField": "version",
            "immutable": ["settlementNo", "voucherId", "targetType", "salesOrderId", "purchaseOrderId", "afterSalesOrderId"],
            "calendarDates": ["bizDate"], "audit": audit_rule(),
        },
    ))

    # 31. printSnapshot (appendOnly)
    entities.append(make_entity(
        "printSnapshot", "不可变打印快照", "仅在出库等事务提交后签发，补打直接复用历史快照绝不触碰库存。",
        [
            id_field(),
            field_def("snapshotNo", "快照号", "string", constraint="req,max=96"),
            field_def("refType", "来源类型", "string", constraint="req,max=32,in=shipment:sales_order:receipt_batch"),
            field_def("refCode", "来源单号", "string", constraint="req,max=96"),
            field_def("templateType", "模板类型", "string", constraint="req,max=32,in=receipt:tag:shipping_label"),
            field_def("payloadText", "快照 JSON 载荷", "string", constraint="req,max=4096", lite=False),
            *audit_fields(include_update=False),
            version_field(),
        ],
        unique=[{"name": "uq_cl_prt_no", "fields": ["snapshotNo"]}],
        caps=make_caps(query=True, get=True, create=False, update=False, delete=False),
        write_rules={
            "apiVersion": "magic.entity-write-rules/v1", "appendOnly": True, "versionField": "version",
            "immutable": ["snapshotNo"], "audit": audit_rule(include_update=False),
        },
    ))

    return entities


def build_metadata(entities: list[dict[str, Any]]) -> dict[str, Any]:
    entity_actions: list[dict[str, str]] = []
    role_by_ea: dict[tuple[str, str], str] = {}
    for ent in sorted(entities, key=lambda x: x["name"]):
        epath = f"{PKG_PATH}/{ent['name']}"
        for act in sorted(ent.get("writeRules", {}).get("actions", []), key=lambda a: a["key"]):
            entity_actions.append({"entity": epath, "action": act["key"]})
            role_by_ea[(ent["name"], act["key"])] = entity_action_role_key(epath, act["key"])

    app_action_key = "audit-ledger-health"
    app_role = app_action_role_key(app_action_key)

    def pick_roles(pairs: list[tuple[str, str]]) -> list[str]:
        return [role_by_ea[p] for p in pairs if p in role_by_ea]

    all_action_roles = [role_by_ea[(e["name"], a["key"])] for e in sorted(entities, key=lambda x: x["name"]) for a in sorted(e.get("writeRules", {}).get("actions", []), key=lambda x: x["key"])]

    templates = [
        {
            "key": "store-owner",
            "name": "店主（全权）",
            "scene": "usage",
            "subjectType": "account",
            "roleKeys": ["application-viewer", "application-data-write", "application-data-delete", *all_action_roles, app_role],
        },
        {
            "key": "buyer",
            "name": "买手",
            "scene": "usage",
            "subjectType": "account",
            "roleKeys": [
                "application-viewer", "application-data-write",
                *pick_roles([
                    ("spuStyle", "archive"), ("spuStyle", "restore"),
                    ("skuItem", "change-barcode"), ("styleAlias", "confirm"), ("styleAlias", "disable"),
                    ("purchaseOrder", "confirm"), ("purchaseOrder", "close"), ("purchaseOrder", "cancel"),
                    ("purchaseLine", "patch-unit-price"),
                    ("inventoryBalance", "inspect-matrix"),
                ]),
            ],
        },
        {
            "key": "retail-sales",
            "name": "零售销售",
            "scene": "usage",
            "subjectType": "account",
            "roleKeys": [
                "application-viewer", "application-data-write",
                *pick_roles([
                    ("inventoryBalance", "inspect-matrix"),
                    ("salesOrder", "preview-quote"), ("salesOrder", "park"), ("salesOrder", "confirm"),
                    ("salesOrder", "complete"), ("salesOrder", "cancel"),
                    ("afterSalesOrder", "await-return"),
                ]),
            ],
        },
        {
            "key": "warehouse-keeper",
            "name": "仓库与理货",
            "scene": "usage",
            "subjectType": "account",
            "roleKeys": [
                "application-viewer", "application-data-write",
                *pick_roles([
                    ("inventoryBalance", "inspect-matrix"),
                    ("openingStockBatch", "commit"), ("openingStockBatch", "cancel"),
                    ("receiptBatch", "allocate"), ("receiptBatch", "close-batch"),
                    ("salesOrder", "mark-partial-shipped"), ("salesOrder", "mark-shipped"),
                    ("shipment", "pack"), ("shipment", "dispatch"), ("shipment", "sign"),
                    ("afterSalesOrder", "inspect-goods"),
                ]),
                app_role,
            ],
        },
        {
            "key": "finance-auditor",
            "name": "财务",
            "scene": "usage",
            "subjectType": "account",
            "roleKeys": [
                "application-viewer", "application-data-write",
                *pick_roles([
                    ("paymentVoucher", "confirm"), ("paymentVoucher", "reverse"),
                    ("afterSalesOrder", "close"), ("purchaseLine", "patch-unit-price"),
                ]),
                app_role,
            ],
        },
        {
            "key": "readonly-auditor",
            "name": "只读审计员",
            "scene": "usage",
            "subjectType": "account",
            "roleKeys": ["application-viewer"],
        },
        {
            "key": "terminal-ingestor",
            "name": "终端采集接入（无动作权）",
            "scene": "usage",
            "subjectType": "endpoint",
            "roleKeys": ["application-data-read", "application-data-write"],
            "builtinRoles": [{"module": "/modules/kernel/runner", "key": "portal-service-invoker"}],
        },
        {
            "key": "observation-ops",
            "name": "运行观察员",
            "scene": "usage",
            "subjectType": "account",
            "roleKeys": ["application-operation-logs-reader", "application-counters-reader", "application-todos-reader"],
        },
    ]

    return {
        "id": 0,
        "uuid": APP_UUID,
        "name": APP_KEY,
        "showName": APP_SHOW_NAME,
        "pkgPrefix": PKG_PREFIX,
        "icon": "",
        "catalog": "核心业务应用",
        "version": BUSINESS_VERSION,
        "email": "",
        "author": "clearledger",
        "description": "服装零售与批发兼营核心进销存与账务内核（单一模型定义应用，对齐 magicPlatform/magicRunner 最新能力合同）。",
        "createTime": 0,
        "updateTime": 0,
        "runtimeType": "model-driven",
        "storage": {
            "required": True,
            "engine": "postgresql",
            "slots": [
                {
                    "name": "primary",
                    "required": True,
                    "isolation": "schema",
                    "extensions": [],
                    "estimatedConnections": 32,
                }
            ],
        },
        "authorization": {
            "builtinContractDigest": BUILTIN_CONTRACT_DIGEST,
            "apiVersion": "magic.application-authorization/v1",
            "dataAccess": [
                {"operation": "delete"},
                {"operation": "read"},
                {"operation": "write"},
            ],
            "entityActions": sorted(entity_actions, key=lambda x: (x["entity"], x["action"])),
            "appActions": [{"action": app_action_key}],
            "builtinRoles": [{"module": "/modules/kernel/runner", "key": "portal-service-invoker"}],
            "permissions": [
                {"key": "builtin-counters.read", "name": "读取应用累加器", "permission": 4},
                {"key": "builtin-operation-logs.read", "name": "读取应用操作日志", "permission": 4},
                {"key": "builtin-todos.read", "name": "读取应用待办", "permission": 4},
            ],
            "templates": templates,
        },
        "actions": [
            {
                "key": app_action_key,
                "showName": "账实健康巡检",
                "description": "汇总负库存挂账、待补进价、未结收货批与待验售后单数量",
                "tone": "primary",
                "priority": 90,
                "confirm": {
                    "required": True,
                    "title": "确认执行账实健康巡检",
                    "message": "将扫描库存余额、收货批次与售后单状态并输出摘要（只读不改数），是否继续？",
                },
                "scriptEffect": script_eff(
                    "clearLedger.auditLedgerHealth",
                    ["inventoryBalance", "purchaseLine", "receiptBatch", "afterSalesOrder"],
                    [],
                    budget_tier="batch",
                ),
            }
        ],
    }


def make_png(width: int, height: int, rgb: tuple[int, int, int]) -> bytes:
    def chunk(ctype: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", zlib.crc32(ctype + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    raw = b"".join(b"\x00" + bytes(rgb) * width for _ in range(height))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")


def write_assets() -> dict[str, Any]:
    ASSET_DIR.mkdir(parents=True, exist_ok=True)
    # Use clean minimal 16x16 valid PNGs and valid minimal baseline JPEGs copied from stdlib-safe bytes
    # Note: for .jpg assets, reuse neutral solid background JPEGs from reference VMI if present, else valid minimal JPEG.
    ref_assets = ROOT.parent / "magicplatform" / "apps" / "models" / "vendor-managed-inventory" / "definition" / "assets"
    files_spec = [
        ("appearance-canvas", "assets/appearance-canvas.png", "image/png", make_png(16, 16, (239, 245, 250))),
        ("appearance-screen", "assets/appearance-screen.png", "image/png", make_png(16, 16, (15, 23, 42))),
    ]
    for key, rel, mime, default_bytes in [
        ("appearance-component", "assets/appearance-component.jpg", "image/jpeg", b""),
        ("appearance-screen-component", "assets/appearance-screen-component.jpg", "image/jpeg", b""),
    ]:
        ref_path = ref_assets / Path(rel).name
        if ref_path.exists():
            data = ref_path.read_bytes()
        else:
            # Minimal valid 1x1 JPEG
            data = bytes.fromhex(
                "ffd8ffe000104a46494600010101004800480000ffdb004300"
                "0302020302020303030304030304050805050404050a070706080c0a0c0c0b0a0b0b0d0e12100d0e110e0b0b1016101113141515150c0f171816141812141514"
                "ffc0000b080001000101011100ffc40014000100000000000000000000000000000009ffc40014100100000000000000000000000000000000ffda0008010100003f00d2cf20ffd9"
            )
        files_spec.append((key, rel, mime, data))

    entries = []
    for key, rel, mime, data in sorted(files_spec, key=lambda x: x[0]):
        out = DEF_DIR / rel
        out.write_bytes(data)
        entries.append({
            "key": key,
            "path": rel,
            "purpose": "page-image",
            "mime": mime,
            "size": len(data),
            "digest": sha256_bytes(data),
        })
    idx = {"schemaVersion": "magic.application-assets/v1", "files": entries}
    (ASSET_DIR / "index.json").write_text(pretty_json(idx), encoding="utf-8")
    return idx


LABEL_FIELD_BY_ENTITY = {
    "store": "name",
    "warehouse": "name",
    "spuStyle": "name",
    "skuItem": "skuCode",
    "party": "name",
    "openingStockBatch": "batchNo",
    "purchaseOrder": "poNo",
    "purchaseLine": "lineKey",
    "receiptBatch": "batchNo",
    "salesOrder": "soNo",
    "salesLine": "lineKey",
    "shipment": "shipmentNo",
    "afterSalesOrder": "asNo",
    "paymentVoucher": "voucherNo",
}


def ev_field_type(tname: str) -> str:
    if tname == "int64":
        return "integer"
    if tname == "float64":
        return "number"
    if tname == "boolean":
        return "boolean"
    if tname in ("string", "datetime"):
        return "string"
    return "object"


def ev_widget(f: dict[str, Any]) -> str:
    tname = f["type"]["name"]
    c = f["spec"]["constraint"]
    if tname not in ("string", "int64", "float64", "boolean", "datetime"):
        return "relation-select"
    if tname == "boolean":
        return "switch"
    if tname == "datetime":
        return "datetime"
    if tname in ("int64", "float64"):
        return "number"
    if "in=" in c:
        return "select"
    return "input"


def build_entity_view(ent: dict[str, Any]) -> dict[str, Any]:
    name = ent["name"]
    caps = {
        c["key"]: c["enabled"]
        for c in ent["serviceExpose"]["capabilities"]
        if c["key"] in ("query", "get", "create", "update", "delete")
    }
    wr = ent.get("writeRules", {})
    audit_set = set((wr.get("audit") or {}).values())
    computed_set = {c["targetField"] for c in wr.get("computed", [])}
    immutable_set = set(wr.get("immutable", []))
    state_field = (wr.get("state") or {}).get("field")
    action_fields = set()
    for a in wr.get("actions", []):
        for k in ("timeField", "subjectField"):
            if a.get(k):
                action_fields.add(a[k])
        action_fields.update(a.get("inputFields", []))
    codegen_set = {b["stageInfo"]["functions"]["insert"]["bindField"] for b in ent.get("blockInfo", []) if b["key"] == "codeGenerator"}
    script_managed_view_fields = {("warehouse", "ledgerSeq")}

    fields_view = []
    list_cols = []
    form_fields = []
    detail_fields = []
    relations = []
    for idx, f in enumerate(ent["fields"], start=1):
        fn = f["name"]
        tname = f["type"]["name"]
        is_rel = f["type"].get("pkgPath") == PKG_PATH
        is_script_managed = (name, fn) in script_managed_view_fields
        is_ro = (
            fn in ("id", "version")
            or fn in audit_set
            or fn in computed_set
            or fn in action_fields
            or fn in codegen_set
            or is_script_managed
            or (fn == state_field and bool(wr.get("actions")))
            or wr.get("appendOnly", False)
        )
        hide_create = fn in ("id", "version") or fn in audit_set or fn in computed_set or fn in action_fields or fn in codegen_set or is_script_managed or (fn == state_field and bool(wr.get("actions")))
        hide_update = fn in ("id", "version") or fn in audit_set or fn in computed_set or fn in action_fields or fn in immutable_set or fn in codegen_set or is_script_managed or (fn == state_field and bool(wr.get("actions")))
        detail_fields.append(fn)
        if not hide_create and not f["spec"]["primaryKey"] and fn not in ("version",):
            form_fields.append(fn)
        if fn not in ("id", "version") and fn not in audit_set and "lite" in f["spec"]["viewDeclare"] and len(list_cols) < 8:
            list_cols.append(fn)
        f_entry: dict[str, Any] = {
            "name": fn,
            "showName": f["showName"],
            "description": f["description"],
            "type": ev_field_type(tname),
            "required": "req" in [t for t in f["spec"]["constraint"].split(",") if t],
            "readonly": is_ro,
            "searchable": tname == "string" and fn not in audit_set and "lite" in f["spec"]["viewDeclare"],
            "sortable": (not is_rel) and tname in ("int64", "string", "datetime") and fn not in audit_set,
            "order": idx,
            "span": 12,
            "hiddenInList": fn in ("id",) or fn in audit_set,
            "hiddenInCreate": hide_create,
            "hiddenInUpdate": hide_update,
            "widget": ev_widget(f),
        }
        if tname == "datetime":
            f_entry["format"] = "date-time"
        fields_view.append(f_entry)
        if is_rel:
            relations.append({
                "field": fn,
                "title": f["showName"],
                "mode": "reference",
                "targetEntity": f"{PKG_PATH}/{tname}",
                "valueField": "id",
                "labelField": LABEL_FIELD_BY_ENTITY[tname],
                "multiple": False,
                "readonly": True,
            })

    PRIMARY_VISIBLE_ENTITIES = {
        "spuStyle", "skuItem", "priceBook", "party",
        "inventoryBalance", "openingStockBatch", "purchaseOrder", "receiptBatch",
        "salesOrder", "shipment", "afterSalesOrder", "paymentVoucher",
        "accountingPeriod", "store", "warehouse",
    }
    ev: dict[str, Any] = {
        "entity": {"name": name, "showName": ent["showName"], "pkgPath": PKG_PATH, "primaryKey": "id"},
        "entry": {"visible": name in PRIMARY_VISIBLE_ENTITIES, "kind": "support", "title": ent["showName"]},
        "capabilities": caps,
        "list": {"layout": "table", "defaultPageSize": 20, "columns": list_cols, "filters": [], "actions": []},
        "detail": {"sections": [{"key": "record", "title": ent["showName"], "fields": detail_fields}]},
        "form": {"sections": [{"key": "record", "title": ent["showName"], "fields": form_fields}]} if (caps["create"] or caps["update"]) else {},
        "fields": fields_view,
    }
    if relations:
        ev["relations"] = relations
    return ev


def cents_presentation(fields: list[tuple[str, str]]) -> dict[str, Any]:
    return {
        "fields": [
            {"field": fn, "label": label, "scale": 100, "precision": 2, "unit": "元"}
            for fn, label in fields
        ]
    }


def build_pages(entities: list[dict[str, Any]]) -> dict[str, Any]:
    ent_map = {e["name"]: e for e in entities}

    def ent_fields(name: str, subset: list[str] | None = None) -> list[str]:
        all_f = [f["name"] for f in ent_map[name]["fields"]]
        if subset is None:
            return all_f
        return [f for f in subset if f in all_f]

    def list_ds(key: str, entity: str, fields: list[str], filters: list[dict[str, Any]] | None = None, max_ps: int = 100) -> dict[str, Any]:
        ds: dict[str, Any] = {
            "key": key,
            "entity": f"{PKG_PATH}/{entity}",
            "mode": "list",
            "fields": fields,
            "authorization": "validated-tenant-and-instance-and-entity-permissions",
            "instanceScope": "current-installation",
            "pagination": {"mode": "cursor", "defaultPageSize": 20, "maxPageSize": max_ps},
            "orderBy": [{"field": "id", "direction": "asc"}],
        }
        if filters:
            ds["filters"] = filters
        return ds

    def detail_ds(key: str, entity: str, fields: list[str]) -> dict[str, Any]:
        return {
            "key": key,
            "entity": f"{PKG_PATH}/{entity}",
            "mode": "detail",
            "fields": fields,
            "record": {"idField": "id", "parameter": "id"},
            "authorization": "validated-tenant-and-instance-and-entity-permissions",
            "instanceScope": "current-installation",
        }

    def options_ds(key: str, entity: str, fields: list[str]) -> dict[str, Any]:
        return {
            "key": key,
            "entity": f"{PKG_PATH}/{entity}",
            "mode": "options",
            "fields": fields,
            "authorization": "validated-tenant-and-instance-and-entity-permissions",
            "instanceScope": "current-installation",
            "pagination": {"mode": "cursor", "defaultPageSize": 20, "maxPageSize": 50},
            "orderBy": [{"field": "id", "direction": "asc"}],
        }

    def f_eq(field: str, kind: str = "string") -> dict[str, Any]:
        return {"field": field, "parameter": field, "operator": "eq", "kind": kind, "required": False}

    def f_contains(field: str) -> dict[str, Any]:
        return {"field": field, "parameter": field, "operator": "contains", "kind": "string", "required": False}

    VALUE_MAPS: dict[str, dict[str, dict[str, str]]] = {
        "common_status": {
            "active": {"label": "启用", "tone": "success"},
            "disabled": {"label": "停用", "tone": "danger"},
            "archived": {"label": "已归档", "tone": "default"},
            "open": {"label": "开放", "tone": "primary"},
            "locked": {"label": "已锁账", "tone": "danger"},
            "temp": {"label": "临时待核", "tone": "warning"},
            "confirmed": {"label": "已确认", "tone": "success"},
            "draft": {"label": "草稿", "tone": "default"},
            "parked": {"label": "挂单", "tone": "warning"},
            "partial": {"label": "部分分款", "tone": "warning"},
            "partial_shipped": {"label": "部分发货", "tone": "warning"},
            "shipped": {"label": "已发货", "tone": "primary"},
            "completed": {"label": "已完结", "tone": "success"},
            "committed": {"label": "已过账", "tone": "success"},
            "closed": {"label": "已结单", "tone": "success"},
            "cancelled": {"label": "已取消", "tone": "default"},
            "picking": {"label": "待打包", "tone": "default"},
            "packed": {"label": "已打包", "tone": "warning"},
            "dispatched": {"label": "已出库", "tone": "primary"},
            "signed": {"label": "已签收", "tone": "success"},
            "reversed": {"label": "已红冲", "tone": "danger"},
            "normal": {"label": "正常", "tone": "success"},
            "negative_debt": {"label": "负库存欠货", "tone": "danger"},
        },
        "storeType": {
            "retail": {"label": "零售门店", "tone": "primary"},
            "wholesale": {"label": "批发档口", "tone": "warning"},
            "online": {"label": "线上渠道", "tone": "success"},
            "hybrid": {"label": "批零兼营", "tone": "primary"},
        },
        "partyType": {
            "customer": {"label": "客户", "tone": "primary"},
            "supplier": {"label": "供应商", "tone": "warning"},
            "both": {"label": "客供双身份", "tone": "success"},
        },
        "priceTier": {
            "retail": {"label": "零售价", "tone": "primary"},
            "wholesale": {"label": "批发价", "tone": "warning"},
            "vip": {"label": "VIP 价", "tone": "success"},
        },
        "costStatus": {
            "pending": {"label": "待核进价", "tone": "warning"},
            "confirmed": {"label": "已核价", "tone": "success"},
        },
        "lineMode": {
            "exact_sku": {"label": "精确 SKU", "tone": "primary"},
            "mixed_price_pool": {"label": "混款价格池", "tone": "warning"},
        },
        "allocStatus": {
            "unclassified": {"label": "未分款", "tone": "warning"},
            "style_only_pending_size": {"label": "待补色码", "tone": "warning"},
            "good_stocked": {"label": "良品入库", "tone": "success"},
            "defective": {"label": "残次隔离", "tone": "danger"},
            "shortage": {"label": "短少", "tone": "danger"},
            "wrong_item": {"label": "错发", "tone": "danger"},
            "overage": {"label": "多发", "tone": "primary"},
        },
        "afterSalesType": {
            "cancel_unshipped": {"label": "未发取消", "tone": "default"},
            "return_goods": {"label": "退货退款", "tone": "warning"},
            "exchange": {"label": "换货", "tone": "primary"},
            "refund_only_allowance": {"label": "仅退款补贴", "tone": "danger"},
        },
        "goodsStatus": {
            "requested": {"label": "已申请", "tone": "default"},
            "awaiting_return": {"label": "待寄回", "tone": "warning"},
            "inspected": {"label": "已验货", "tone": "primary"},
            "not_required": {"label": "无需退货", "tone": "default"},
            "closed": {"label": "已结单", "tone": "success"},
        },
        "financeStatus": {
            "unsettled": {"label": "未结算", "tone": "warning"},
            "partial_settled": {"label": "部分结算", "tone": "primary"},
            "settled": {"label": "已结清", "tone": "success"},
        },
        "direction": {
            "in_receipt": {"label": "收款", "tone": "success"},
            "out_payment": {"label": "付款", "tone": "warning"},
            "refund_out": {"label": "退客户款", "tone": "danger"},
            "refund_in": {"label": "供应商退款", "tone": "primary"},
            "return_in": {"label": "退货入", "tone": "warning"},
            "exchange_out": {"label": "换货出", "tone": "primary"},
        },
        "channel": {
            "wechat": {"label": "微信", "tone": "success"},
            "alipay": {"label": "支付宝", "tone": "primary"},
            "bank": {"label": "银行转账", "tone": "default"},
            "cash": {"label": "现金", "tone": "warning"},
            "balance_offset": {"label": "余额抵扣", "tone": "default"},
        },
        "orderType": {
            "normal": {"label": "常规订货", "tone": "primary"},
            "presale_agg": {"label": "预售汇总", "tone": "warning"},
            "spot": {"label": "现货快补", "tone": "success"},
        },
        "bucket": {
            "on_hand_good": {"label": "正品在库", "tone": "success"},
            "reserved": {"label": "销售占用", "tone": "warning"},
            "purchase_in_transit": {"label": "采购在途", "tone": "primary"},
            "defective": {"label": "残次隔离", "tone": "danger"},
            "negative_debt": {"label": "负库存欠货", "tone": "danger"},
        },
        "supplierSupplyStatus": {
            "available": {"label": "正常供货", "tone": "success"},
            "tight": {"label": "紧缺", "tone": "warning"},
            "discontinued": {"label": "停产", "tone": "danger"},
        },
        "inspectCondition": {
            "pending": {"label": "待验", "tone": "warning"},
            "good": {"label": "完好良品", "tone": "success"},
            "defective": {"label": "残次", "tone": "danger"},
        },
        "scope": {
            "style": {"label": "款级", "tone": "primary"},
            "color": {"label": "色级", "tone": "warning"},
            "sku": {"label": "SKU级", "tone": "success"},
            "batch": {"label": "批次级", "tone": "default"},
        },
        "orderSource": {
            "pos": {"label": "门店收银", "tone": "primary"},
            "wholesale": {"label": "批发开单", "tone": "warning"},
            "online": {"label": "线上订单", "tone": "success"},
            "manual": {"label": "人工补单", "tone": "default"},
        },
        "splitShipPolicy": {
            "allow_split": {"label": "允许拆包", "tone": "success"},
            "ship_complete": {"label": "齐货整发", "tone": "warning"},
        },
        "settlementMode": {
            "cash": {"label": "现结", "tone": "success"},
            "monthly": {"label": "月结", "tone": "warning"},
            "prepaid": {"label": "预付", "tone": "primary"},
        },
        "freightPayer": {
            "seller": {"label": "卖家承担", "tone": "warning"},
            "buyer": {"label": "买家承担", "tone": "primary"},
            "cod": {"label": "到付", "tone": "default"},
        },
        "targetType": {
            "opening_balance": {"label": "期初余额", "tone": "default"},
            "purchase_order": {"label": "采购单", "tone": "warning"},
            "sales_order": {"label": "销售单", "tone": "primary"},
            "after_sales": {"label": "售后单", "tone": "danger"},
        },
    }
    COPYABLE_FIELDS = {
        "storeCode", "warehouseCode", "styleCode", "skuCode", "barcode",
        "partyCode", "poNo", "batchNo", "soNo", "shipmentNo", "asNo",
        "voucherNo", "ledgerNo", "entryNo", "snapshotNo", "settlementNo", "trackingNo",
    }
    BOOLEAN_FIELDS = {
        "isDefault", "allowNegativeStock", "preferMemoryPrice", "enableDailyClosing",
        "stockedApplied", "isGift", "isDropship", "negativeStockFlag",
        "isInternalOffset", "isReversal", "applied", "isCover", "requireReceiveFirst",
    }

    def rich_pres(
        visible_fields: list[str],
        cents: list[tuple[str, str]] | None = None,
        *,
        is_form: bool = False,
        extra_thresholds: dict[str, list[dict[str, Any]]] | None = None,
        frame_title: str | None = None,
    ) -> dict[str, Any] | None:
        vset = set(visible_fields)
        by_field: dict[str, dict[str, Any]] = {}
        for fn, label in (cents or []):
            if fn in vset:
                item: dict[str, Any] = {"field": fn, "label": label, "scale": 100, "precision": 2, "unit": "元"}
                if not is_form:
                    item["thousandSeparator"] = True
                by_field[fn] = item
        if not is_form:
            for fn in visible_fields:
                if fn in COPYABLE_FIELDS:
                    by_field.setdefault(fn, {"field": fn})["copyable"] = True
                if fn in BOOLEAN_FIELDS:
                    by_field.setdefault(fn, {"field": fn})["booleanLabels"] = {"true": "是", "false": "否"}
                vm = VALUE_MAPS.get("common_status") if fn == "status" else VALUE_MAPS.get(fn)
                if vm:
                    ent_p = by_field.setdefault(fn, {"field": fn})
                    ent_p["display"] = "tag"
                    ent_p["valueMap"] = vm
                if extra_thresholds and fn in extra_thresholds:
                    by_field.setdefault(fn, {"field": fn})["thresholds"] = extra_thresholds[fn]
        out: dict[str, Any] = {}
        if frame_title and not is_form:
            out["frame"] = {"title": frame_title, "showTitle": True, "borderWidth": 1}
        if by_field:
            out["fields"] = list(by_field.values())
        return out or None

    data_sources = [
        # Aggregates, Groups & UTC Time-Buckets for overview / screen / boards
        {
            "key": "A-inventory", "entity": f"{PKG_PATH}/inventoryBalance", "mode": "aggregate",
            "fields": ["id", "onHandGood", "availableQty", "negativeDebtQty", "defectiveQty", "purchaseInTransit", "status"],
            "metrics": [
                {"key": "skuBalanceCount", "operation": "count"},
                {"key": "onHandSum", "operation": "sum", "field": "onHandGood"},
                {"key": "availableSum", "operation": "sum", "field": "availableQty"},
                {"key": "negativeDebtSum", "operation": "sum", "field": "negativeDebtQty"},
                {"key": "defectiveSum", "operation": "sum", "field": "defectiveQty"},
                {"key": "inTransitSum", "operation": "sum", "field": "purchaseInTransit"},
            ],
            "authorization": "validated-tenant-and-instance-and-entity-permissions",
            "instanceScope": "current-installation", "pagination": None,
        },
        {
            "key": "A-sales", "entity": f"{PKG_PATH}/salesOrder", "mode": "aggregate",
            "fields": ["id", "grossAmountCents", "settledCents", "status"],
            "metrics": [
                {"key": "salesCount", "operation": "count"},
                {"key": "salesGrossSum", "operation": "sum", "field": "grossAmountCents"},
                {"key": "salesSettledSum", "operation": "sum", "field": "settledCents"},
            ],
            "authorization": "validated-tenant-and-instance-and-entity-permissions",
            "instanceScope": "current-installation", "pagination": None,
        },
        {
            "key": "A-purchases", "entity": f"{PKG_PATH}/purchaseOrder", "mode": "aggregate",
            "fields": ["id", "totalAmountCents", "settledCents", "status"],
            "metrics": [
                {"key": "poCount", "operation": "count"},
                {"key": "poTotalSum", "operation": "sum", "field": "totalAmountCents"},
            ],
            "authorization": "validated-tenant-and-instance-and-entity-permissions",
            "instanceScope": "current-installation", "pagination": None,
        },
        {
            "key": "TB-ledger-daily", "entity": f"{PKG_PATH}/inventoryLedger", "mode": "time-bucket",
            "fields": ["id", "createdAt"],
            "bucket": {"field": "createdAt", "interval": "day", "maxBuckets": 31, "maxPoints": 31},
            "metrics": [{"key": "id", "operation": "count"}],
            "timeWindow": {"field": "createdAt", "defaultHours": 168, "maxHours": 744, "bounds": "[from,to)", "timezone": "UTC"},
            "authorization": "validated-tenant-and-instance-and-entity-permissions",
            "instanceScope": "current-installation", "pagination": None,
        },
        {
            "key": "TB-sales-daily", "entity": f"{PKG_PATH}/salesOrder", "mode": "time-bucket",
            "fields": ["id", "createdAt", "grossAmountCents"],
            "bucket": {"field": "createdAt", "interval": "day", "maxBuckets": 31, "maxPoints": 62},
            "metrics": [
                {"key": "id", "operation": "count"},
                {"key": "grossAmountCents", "operation": "sum", "field": "grossAmountCents"},
            ],
            "timeWindow": {"field": "createdAt", "defaultHours": 168, "maxHours": 744, "bounds": "[from,to)", "timezone": "UTC"},
            "authorization": "validated-tenant-and-instance-and-entity-permissions",
            "instanceScope": "current-installation", "pagination": None,
        },
        {
            "key": "G-sales-status", "entity": f"{PKG_PATH}/salesOrder", "mode": "group",
            "fields": ["id", "status"], "groupBy": ["status"],
            "metrics": [{"key": "count", "operation": "count"}],
            "authorization": "validated-tenant-and-instance-and-entity-permissions",
            "instanceScope": "current-installation", "pagination": None,
        },
        {
            "key": "G-po-status", "entity": f"{PKG_PATH}/purchaseOrder", "mode": "group",
            "fields": ["id", "status"], "groupBy": ["status"],
            "metrics": [{"key": "count", "operation": "count"}],
            "authorization": "validated-tenant-and-instance-and-entity-permissions",
            "instanceScope": "current-installation", "pagination": None,
        },
        {
            "key": "G-as-status", "entity": f"{PKG_PATH}/afterSalesOrder", "mode": "group",
            "fields": ["id", "goodsStatus"], "groupBy": ["goodsStatus"],
            "metrics": [{"key": "count", "operation": "count"}],
            "authorization": "validated-tenant-and-instance-and-entity-permissions",
            "instanceScope": "current-installation", "pagination": None,
        },
        # Board-paired filtered list + group sources (matching filters for ResolveGroupedBoard)
        list_ds(
            "R-purchaseOrder-board", "purchaseOrder",
            ["id", "poNo", "storeId", "warehouseId", "supplierId", "orderType", "bizDate", "totalAmountCents", "settledCents", "status", "version"],
            filters=[{"field": "status", "parameter": "status", "operator": "eq", "kind": "string", "required": False, "maxValues": 10}],
        ),
        {
            "key": "G-po-board", "entity": f"{PKG_PATH}/purchaseOrder", "mode": "group",
            "fields": ["id", "status", "storeId"], "groupBy": ["status"],
            "filters": [{"field": "status", "parameter": "status", "operator": "eq", "kind": "string", "required": False, "maxValues": 10}],
            "metrics": [{"key": "count", "operation": "count"}],
            "authorization": "validated-tenant-and-instance-and-entity-permissions",
            "instanceScope": "current-installation", "pagination": None,
        },
        list_ds(
            "R-salesOrder-board", "salesOrder",
            ["id", "soNo", "storeId", "warehouseId", "customerId", "bizDate", "grossAmountCents", "headerDiscountCents", "settledCents", "status", "version"],
            filters=[{"field": "status", "parameter": "status", "operator": "eq", "kind": "string", "required": False, "maxValues": 10}],
        ),
        {
            "key": "G-sales-board", "entity": f"{PKG_PATH}/salesOrder", "mode": "group",
            "fields": ["id", "status", "storeId"], "groupBy": ["status"],
            "filters": [{"field": "status", "parameter": "status", "operator": "eq", "kind": "string", "required": False, "maxValues": 10}],
            "metrics": [{"key": "count", "operation": "count"}],
            "authorization": "validated-tenant-and-instance-and-entity-permissions",
            "instanceScope": "current-installation", "pagination": None,
        },
        # List, Detail, Options sources (61 active sources total)
        list_ds("R-store", "store", ["id", "storeCode", "name", "storeType", "status", "version"]),
        list_ds("R-warehouse", "warehouse", ["id", "warehouseCode", "name", "address", "ledgerSeq", "status", "version"]),
        list_ds("R-storeWarehouseBinding", "storeWarehouseBinding", ["id", "bindingKey", "storeId", "warehouseId", "isDefault", "status", "version"], filters=[f_eq("status"), f_eq("isDefault", "boolean")]),
        list_ds("R-storePolicy", "storePolicy", ["id", "policyKey", "storeId", "allowNegativeStock", "costMethod", "delayedPriceStrategy", "landedCostMode", "preferMemoryPrice", "enableDailyClosing", "version"]),
        list_ds("R-accountingPeriod", "accountingPeriod", ["id", "periodKey", "storeId", "lockBeforeDate", "status", "version"], filters=[f_eq("status")]),
        list_ds("R-spuStyle", "spuStyle", ["id", "styleCode", "name", "category", "season", "status", "version"], filters=[f_eq("status"), f_contains("category"), f_contains("season"), f_contains("name")]),
        list_ds("R-skuItem", "skuItem", ["id", "skuCode", "spuId", "colorName", "colorFamily", "sizeSystem", "sizeRaw", "sizeNorm", "unit", "barcode", "supplierSupplyStatus", "status", "version"], filters=[f_eq("status"), f_eq("sizeSystem"), f_eq("supplierSupplyStatus"), f_contains("colorName"), f_contains("barcode")]),
        list_ds("R-styleAlias", "styleAlias", ["id", "aliasKey", "spuId", "skuId", "aliasText", "scope", "status", "version"], filters=[f_eq("status"), f_eq("scope"), f_contains("aliasText")]),
        list_ds("R-styleMediaEvidence", "styleMediaEvidence", ["id", "evidenceKey", "spuId", "skuId", "mediaType", "storageUri", "sha256", "isCover", "version"]),
        list_ds("R-priceBook", "priceBook", ["id", "priceKey", "storeId", "skuId", "priceTier", "amountCents", "minPackQty", "status", "version"], filters=[f_eq("priceTier"), f_eq("status")]),
        list_ds("R-party", "party", ["id", "partyCode", "partyType", "name", "phone", "priceTier", "settlementMode", "arBalanceCents", "apBalanceCents", "status", "version"], filters=[f_eq("partyType"), f_eq("priceTier"), f_eq("status"), f_contains("name")]),
        list_ds("R-partyAddress", "partyAddress", ["id", "addressKey", "partyId", "role", "contactName", "phone", "fullAddress", "isDefault", "version"]),
        list_ds("R-partyPriceMemory", "partyPriceMemory", ["id", "memoryKey", "partyId", "skuId", "lastUnitPriceCents", "lastOrderCode", "version"]),
        list_ds("R-inventoryBalance", "inventoryBalance", ["id", "balanceKey", "warehouseId", "skuId", "binCode", "onHandGood", "reservedQty", "availableQty", "purchaseInTransit", "defectiveQty", "negativeDebtQty", "costStatus", "status", "version"], filters=[f_eq("status"), f_eq("costStatus"), f_contains("binCode")]),
        list_ds("R-inventoryLedger", "inventoryLedger", ["id", "ledgerNo", "warehouseId", "skuId", "bucket", "deltaQty", "balanceAfter", "refType", "refCode", "bizDate", "version"], filters=[f_eq("bucket"), f_eq("refType"), f_eq("bizDate"), f_contains("refCode")]),
        list_ds("R-openingStockBatch", "openingStockBatch", ["id", "batchNo", "storeId", "warehouseId", "bizDate", "status", "version"], filters=[f_eq("status"), f_eq("bizDate")]),
        list_ds("R-openingStockLine", "openingStockLine", ["id", "lineKey", "batchId", "skuId", "binCode", "qty", "unitCostCents", "version"]),
        list_ds("R-purchaseLine", "purchaseLine", ["id", "lineKey", "purchaseOrderId", "lineMode", "skuId", "description", "orderedQty", "receivedQty", "unitPriceCents", "lineAmountCents", "costStatus", "version"], filters=[f_eq("lineMode"), f_eq("costStatus")]),
        list_ds("R-receiptBatch", "receiptBatch", ["id", "batchNo", "purchaseOrderId", "storeId", "warehouseId", "actualArrivedQty", "bizDate", "status", "version"], filters=[f_eq("status"), f_eq("bizDate")]),
        list_ds("R-receiptAllocation", "receiptAllocation", ["id", "allocKey", "receiptBatchId", "purchaseLineId", "spuId", "skuId", "allocStatus", "qty", "unitCostCents", "stockedApplied", "version"]),
        list_ds("R-skuCostLedger", "skuCostLedger", ["id", "entryNo", "warehouseId", "skuId", "costStatus", "unitCostCents", "movingAvgCostCents", "adjustmentDeltaCents", "refCode", "bizDate", "version"], filters=[f_eq("costStatus"), f_eq("bizDate"), f_contains("refCode")]),
        list_ds("R-salesLine", "salesLine", ["id", "lineKey", "salesOrderId", "skuId", "qty", "shippedQty", "cancelledQty", "returnedQty", "listPriceCents", "dealPriceCents", "lineSubtotalCents", "allocatedNetCents", "isGift", "isDropship", "negativeStockFlag", "version"]),
        list_ds("R-shipment", "shipment", ["id", "shipmentNo", "storeId", "warehouseId", "carrier", "trackingNo", "bizDate", "status", "version"], filters=[f_eq("status"), f_eq("bizDate")]),
        list_ds("R-shipmentItem", "shipmentItem", ["id", "itemKey", "shipmentId", "salesLineId", "qty", "version"]),
        list_ds("R-afterSalesOrder", "afterSalesOrder", ["id", "asNo", "storeId", "warehouseId", "originSalesOrderId", "afterSalesType", "bizDate", "goodsStatus", "financeStatus", "internalOffsetCents", "refundDueCents", "refundPaidCents", "version"], filters=[f_eq("afterSalesType"), f_eq("goodsStatus"), f_eq("financeStatus"), f_eq("bizDate")]),
        list_ds("R-afterSaleLine", "afterSaleLine", ["id", "lineKey", "afterSalesOrderId", "direction", "originSalesLineId", "skuId", "qty", "unitRefundCents", "lineRefundCents", "inspectCondition", "version"]),
        list_ds("R-paymentVoucher", "paymentVoucher", ["id", "voucherNo", "storeId", "partyId", "direction", "channel", "amountCents", "unallocatedCents", "bizDate", "status", "version"], filters=[f_eq("direction"), f_eq("channel"), f_eq("status"), f_eq("bizDate")]),
        list_ds("R-arApSettlement", "arApSettlement", ["id", "settlementNo", "voucherId", "targetType", "salesOrderId", "purchaseOrderId", "afterSalesOrderId", "settledCents", "isInternalOffset", "isReversal", "applied", "bizDate", "version"]),
        list_ds("R-printSnapshot", "printSnapshot", ["id", "snapshotNo", "refType", "refCode", "templateType", "version"], filters=[f_eq("refType"), f_eq("templateType"), f_contains("refCode")]),
        # Details
        detail_ds("D-storeWarehouseBinding", "storeWarehouseBinding", ["id", "bindingKey", "storeId", "warehouseId", "isDefault", "status", "version"]),
        detail_ds("D-storePolicy", "storePolicy", ["id", "policyKey", "storeId", "allowNegativeStock", "costMethod", "delayedPriceStrategy", "landedCostMode", "preferMemoryPrice", "enableDailyClosing", "version"]),
        detail_ds("D-spuStyle", "spuStyle", ["id", "styleCode", "name", "category", "season", "fabric", "collar", "silhouette", "notes", "defaultSupplierId", "status", "version"]),
        detail_ds("D-styleMediaEvidence", "styleMediaEvidence", ["id", "evidenceKey", "spuId", "skuId", "mediaType", "storageUri", "sha256", "isCover", "sourceRef", "version"]),
        detail_ds("D-priceBook", "priceBook", ["id", "priceKey", "storeId", "skuId", "priceTier", "amountCents", "minPackQty", "status", "version"]),
        detail_ds("D-party", "party", ["id", "partyCode", "partyType", "name", "nickname", "phone", "phoneTail", "priceTier", "settlementMode", "arBalanceCents", "apBalanceCents", "status", "version"]),
        detail_ds("D-openingStockBatch", "openingStockBatch", ["id", "batchNo", "storeId", "warehouseId", "bizDate", "notes", "status", "version"]),
        detail_ds("D-salesOrder", "salesOrder", ["id", "soNo", "storeId", "warehouseId", "customerId", "orderSource", "splitShipPolicy", "bizDate", "grossAmountCents", "headerDiscountCents", "settledCents", "shipContactName", "shipPhone", "shipFullAddress", "shipNote", "status", "version"]),
        detail_ds("D-purchaseOrder", "purchaseOrder", ["id", "poNo", "storeId", "warehouseId", "supplierId", "orderType", "paymentTerms", "bizDate", "totalAmountCents", "settledCents", "status", "version"]),
        detail_ds("D-receiptBatch", "receiptBatch", ["id", "batchNo", "purchaseOrderId", "storeId", "warehouseId", "actualArrivedQty", "bizDate", "status", "version"]),
        detail_ds("D-shipment", "shipment", ["id", "shipmentNo", "storeId", "warehouseId", "carrier", "trackingNo", "estFreightCents", "actualFreightCents", "freightPayer", "isDropship", "bizDate", "status", "version"]),
        detail_ds("D-afterSalesOrder", "afterSalesOrder", ["id", "asNo", "storeId", "warehouseId", "originSalesOrderId", "afterSalesType", "bizDate", "goodsStatus", "financeStatus", "internalOffsetCents", "refundDueCents", "refundPaidCents", "requireReceiveFirst", "version"]),
        detail_ds("D-paymentVoucher", "paymentVoucher", ["id", "voucherNo", "storeId", "partyId", "direction", "channel", "amountCents", "unallocatedCents", "bizDate", "evidenceUri", "externalPayRef", "status", "version"]),
        # Options for forms & selectors (including FK projections for optionCascades)
        options_ds("O-store", "store", ["id", "name", "storeCode"]),
        options_ds("O-warehouse", "warehouse", ["id", "name", "warehouseCode"]),
        options_ds("O-spuStyle", "spuStyle", ["id", "name", "styleCode"]),
        options_ds("O-skuItem", "skuItem", ["id", "skuCode", "spuId", "colorName", "sizeRaw"]),
        options_ds("O-party", "party", ["id", "name", "partyCode"]),
        options_ds("O-purchaseOrder", "purchaseOrder", ["id", "poNo"]),
        options_ds("O-salesOrder", "salesOrder", ["id", "soNo"]),
    ]
    ds_by_key = {ds["key"]: ds for ds in data_sources}

    def table_comp(
        key: str,
        entity: str,
        ds: str,
        cols: list[str],
        *,
        order: int = 1,
        span: int = 24,
        acts: list[str] | None = None,
        detail_page: str | None = None,
        create_page: str | None = None,
        editor_page: str | None = None,
        readonly: bool = False,
        selection_from: str | None = None,
        relation_field: str | None = None,
        cents: list[tuple[str, str]] | None = None,
        extra_thresholds: dict[str, list[dict[str, Any]]] | None = None,
        frame_title: str | None = None,
    ) -> dict[str, Any]:
        props: dict[str, Any] = {"entity": f"{PKG_PATH}/{entity}", "columns": cols}
        ds_filters = ds_by_key[ds].get("filters", [])
        if ds_filters:
            props["filters"] = [f["field"] for f in ds_filters]
        if acts:
            props["actions"] = acts
        elif readonly:
            props["readonly"] = True
        if detail_page:
            props["detailPage"] = detail_page
        if create_page:
            props["createPage"] = create_page
        if editor_page:
            props["editorPage"] = editor_page
        if selection_from and relation_field:
            props["selectionFrom"] = selection_from
            props["relationField"] = relation_field
        comp: dict[str, Any] = {
            "key": key,
            "type": "entity-table",
            "dataSources": [ds],
            "layout": {"order": order, "span": span},
            "properties": props,
        }
        pres = rich_pres(cols, cents, extra_thresholds=extra_thresholds, frame_title=frame_title)
        if pres:
            comp["presentation"] = pres
        return comp

    def simple_table_page(
        key: str,
        title: str,
        entity: str,
        ds: str,
        cols: list[str],
        acts: list[str] | None = None,
        detail_page: str | None = None,
        create_page: str | None = None,
        editor_page: str | None = None,
        toolbar: list[str] | None = None,
        cents: list[tuple[str, str]] | None = None,
        extra_thresholds: dict[str, list[dict[str, Any]]] | None = None,
        readonly: bool = False,
    ) -> dict[str, Any]:
        comp = table_comp(
            f"{key}-table", entity, ds, cols,
            acts=acts, detail_page=detail_page, create_page=create_page,
            editor_page=editor_page, readonly=readonly,
            cents=cents, extra_thresholds=extra_thresholds,
        )
        pg: dict[str, Any] = {
            "key": key, "title": title, "routes": [f"/{key}"], "navigation": True,
            "layout": {"type": "responsive-grid", "columns": 24, "gap": 16},
            "routeParameters": [], "components": [comp], "description": title,
        }
        if toolbar:
            pg["toolbarActions"] = toolbar
        return pg

    def detail_page(
        key: str,
        title: str,
        entity: str,
        ds: str,
        fields: list[str],
        acts: list[str],
        related: list[dict[str, Any]],
        cents: list[tuple[str, str]] | None = None,
    ) -> dict[str, Any]:
        summary: dict[str, Any] = {
            "key": f"{key}-summary", "type": "entity-summary", "dataSources": [ds],
            "parameters": {"id": {"from": "route", "name": "id"}},
            "layout": {"order": 1, "span": 24},
            "properties": {"entity": f"{PKG_PATH}/{entity}", "fields": fields, "actions": acts},
        }
        pres = rich_pres(fields, cents)
        if pres:
            summary["presentation"] = pres
        comps: list[dict[str, Any]] = [summary]
        for idx, rel in enumerate(related, start=2):
            rprops: dict[str, Any] = {"entity": f"{PKG_PATH}/{rel['entity']}", "relationField": rel["relationField"]}
            if rel.get("actions"):
                rprops["actions"] = rel["actions"]
            if rel.get("createPage"):
                rprops["createPage"] = rel["createPage"]
            if rel.get("editorPage"):
                rprops["editorPage"] = rel["editorPage"]
            if rel.get("createPrefill"):
                rprops["createPrefill"] = [{"field": pf, "from": "routeRecord", "path": "id"} for pf in rel["createPrefill"]]
            if rel.get("inlineEdit"):
                rprops["inlineEdit"] = rel["inlineEdit"]
            rcomp: dict[str, Any] = {
                "key": rel["key"], "type": "related-records", "dataSources": [rel["ds"]],
                "parameters": {"id": {"from": "route", "name": "id"}},
                "layout": {"order": idx, "span": 24},
                "properties": rprops,
            }
            rel_fields = ds_by_key[rel["ds"]]["fields"]
            rpres = rich_pres(rel_fields, rel.get("cents"))
            if rpres:
                rcomp["presentation"] = rpres
            comps.append(rcomp)
        comps.append({
            "key": f"{key}-audit-log", "type": "record-audit-log", "dataSources": [],
            "layout": {"order": len(comps) + 1, "span": 24},
            "properties": {
                "title": "单据操作审计",
                "resourceType": f"{PKG_PATH}/{entity}",
                "pageSize": 20,
                "unauthorizedBehavior": "hide",
            },
        })
        return {
            "key": key, "title": title, "routes": [f"/{key}/:id"], "navigation": False,
            "layout": {"type": "summary-and-tabs", "columns": 24, "gap": 16},
            "routeParameters": ["id"], "components": comps, "description": title,
        }

    def create_form_page(
        key: str,
        title: str,
        entity: str,
        ds_list: list[str],
        sections: list[dict[str, Any]],
        *,
        prefill: list[str] | None = None,
        readonly_fields: list[str] | None = None,
        cascades: list[dict[str, Any]] | None = None,
        pres: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        props: dict[str, Any] = {
            "entity": f"{PKG_PATH}/{entity}",
            "mode": "create",
            "submitWritableFieldsOnly": True,
            "sections": sections,
            "readonlyFields": readonly_fields or ["version"],
        }
        if prefill:
            props["createPrefill"] = prefill
        if cascades:
            props["optionCascades"] = cascades
        comp: dict[str, Any] = {
            "key": f"{key}-form", "type": "entity-form", "dataSources": ds_list,
            "layout": {"order": 1, "span": 24}, "properties": props,
        }
        if pres:
            comp["presentation"] = pres
        return {
            "key": key, "title": title, "routes": [f"/{key}"], "navigation": False,
            "layout": {"type": "grouped-form", "columns": 24, "gap": 16},
            "routeParameters": [], "components": [comp], "description": title,
        }

    def edit_form_page(
        key: str,
        title: str,
        entity: str,
        record_ds: str,
        option_ds_list: list[str],
        sections: list[dict[str, Any]],
        *,
        prefill: list[str] | None = None,
        readonly_fields: list[str] | None = None,
        cascades: list[dict[str, Any]] | None = None,
        pres: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        props: dict[str, Any] = {
            "entity": f"{PKG_PATH}/{entity}",
            "recordSource": record_ds,
            "loadRecordWhen": "id-present",
            "submitWritableFieldsOnly": True,
            "sections": sections,
            "readonlyFields": readonly_fields or ["version"],
        }
        if prefill:
            props["createPrefill"] = prefill
        if cascades:
            props["optionCascades"] = cascades
        comp: dict[str, Any] = {
            "key": f"{key}-form",
            "type": "entity-form",
            "dataSources": [record_ds, *option_ds_list],
            "parameters": {"id": {"from": "route", "name": "id"}},
            "layout": {"order": 1, "span": 24},
            "properties": props,
        }
        if pres:
            comp["presentation"] = pres
        return {
            "key": key,
            "title": title,
            "routes": [f"/{key}", f"/{key}/:id"],
            "navigation": False,
            "layout": {"type": "grouped-form", "columns": 24, "gap": 16},
            "routeParameters": ["id"],
            "routeParameterRules": {"id": {"requiredForRoutes": [f"/{key}/:id"]}},
            "components": [comp],
            "description": title,
        }

    sku_cascade = [{"field": "skuId", "dependsOn": [{"formField": "spuId", "targetRelationField": "spuId", "required": False}]}]

    def store_selector(key: str) -> dict[str, Any]:
        return {
            "key": key,
            "type": "entity-selector",
            "dataSources": ["O-store"],
            "layout": {"order": 0, "span": 24},
            "properties": {"multiple": False, "maxSelected": 1, "valueField": "id", "labelField": "name"},
        }

    pages = [
        # === 1. 经营驾驶舱 ===
        {
            "key": "overview", "title": "经营工作台", "routes": ["/overview"], "navigation": True,
            "layout": {"type": "responsive-grid", "columns": 24, "gap": 16}, "routeParameters": [],
            "appearance": {"background": {"color": "#EFF5FA", "image": {"mode": "asset", "assetKey": "appearance-canvas"}}},
            "presentationDefaults": {"background": {"color": "#FFFFFFE6"}, "borderWidth": 1},
            "toolbarActions": ["audit-ledger-health"],
            "components": [
                {
                    "key": "overview-inventory", "type": "metric-group", "dataSources": ["A-inventory"],
                    "layout": {"order": 1, "span": 10},
                    "presentation": {
                        "frame": {"title": "多态库存概览", "showTitle": True, "borderWidth": 1},
                        "metrics": {
                            "itemLabels": {
                                "skuBalanceCount": "SKU 余额条目", "onHandSum": "正品实存合计",
                                "availableSum": "可用库存合计", "negativeDebtSum": "负库存挂账",
                                "defectiveSum": "残次隔离", "inTransitSum": "采购在途",
                            },
                            "itemUnits": {
                                "skuBalanceCount": "条", "onHandSum": "件", "availableSum": "件",
                                "negativeDebtSum": "件", "defectiveSum": "件", "inTransitSum": "件",
                            },
                            "itemTones": {
                                "skuBalanceCount": "primary", "onHandSum": "success", "availableSum": "primary",
                                "negativeDebtSum": "danger", "defectiveSum": "warning", "inTransitSum": "default",
                            },
                        },
                    },
                    "properties": {
                        "metrics": ["skuBalanceCount", "onHandSum", "availableSum", "negativeDebtSum", "defectiveSum", "inTransitSum"],
                        "links": {
                            "skuBalanceCount": "inventory",
                            "onHandSum": "inventory",
                            "availableSum": "inventory",
                            "negativeDebtSum": "inventory",
                            "defectiveSum": "inventory",
                            "inTransitSum": "purchases",
                        },
                        "linkBindings": {
                            "skuBalanceCount": {"source": "R-inventoryBalance", "parameters": [], "preserveWindow": False},
                            "onHandSum": {"source": "R-inventoryBalance", "parameters": [], "preserveWindow": False},
                            "availableSum": {"source": "R-inventoryBalance", "parameters": [], "preserveWindow": False},
                            "negativeDebtSum": {"source": "R-inventoryBalance", "parameters": [{"name": "status", "value": {"kind": "string", "text": "negative_debt"}}], "preserveWindow": False},
                            "defectiveSum": {"source": "R-inventoryBalance", "parameters": [], "preserveWindow": False},
                            "inTransitSum": {"source": "R-purchaseOrder-board", "parameters": [{"name": "status", "value": {"kind": "string", "text": "confirmed"}}], "preserveWindow": False},
                        },
                    },
                },
                {
                    "key": "overview-sales", "type": "metric-group", "dataSources": ["A-sales"],
                    "layout": {"order": 2, "span": 8},
                    "presentation": {
                        "frame": {"title": "销售汇总", "showTitle": True, "borderWidth": 1},
                        "metrics": {
                            "itemLabels": {"salesCount": "销售单总数", "salesGrossSum": "折前总额", "salesSettledSum": "已核销"},
                            "itemUnits": {"salesCount": "单", "salesGrossSum": "元", "salesSettledSum": "元"},
                            "itemScales": {"salesGrossSum": 100, "salesSettledSum": 100},
                            "itemPrecisions": {"salesGrossSum": 2, "salesSettledSum": 2},
                            "itemTones": {"salesCount": "primary", "salesGrossSum": "success", "salesSettledSum": "primary"},
                        },
                    },
                    "properties": {
                        "metrics": ["salesCount", "salesGrossSum", "salesSettledSum"],
                        "links": {"salesCount": "sales", "salesGrossSum": "sales", "salesSettledSum": "sales"},
                        "linkBindings": {
                            "salesCount": {"source": "R-salesOrder-board", "parameters": [], "preserveWindow": False},
                            "salesGrossSum": {"source": "R-salesOrder-board", "parameters": [], "preserveWindow": False},
                            "salesSettledSum": {"source": "R-salesOrder-board", "parameters": [], "preserveWindow": False},
                        },
                    },
                },
                {
                    "key": "overview-po", "type": "metric-group", "dataSources": ["A-purchases"],
                    "layout": {"order": 3, "span": 6},
                    "presentation": {
                        "frame": {"title": "采购汇总", "showTitle": True, "borderWidth": 1},
                        "metrics": {
                            "itemLabels": {"poCount": "采购单总数", "poTotalSum": "采购总额"},
                            "itemUnits": {"poCount": "单", "poTotalSum": "元"},
                            "itemScales": {"poTotalSum": 100},
                            "itemPrecisions": {"poTotalSum": 2},
                            "itemTones": {"poCount": "primary", "poTotalSum": "warning"},
                        },
                    },
                    "properties": {
                        "metrics": ["poCount", "poTotalSum"],
                        "links": {"poCount": "purchases", "poTotalSum": "purchases"},
                        "linkBindings": {
                            "poCount": {"source": "R-purchaseOrder-board", "parameters": [], "preserveWindow": False},
                            "poTotalSum": {"source": "R-purchaseOrder-board", "parameters": [], "preserveWindow": False},
                        },
                    },
                },
                {
                    "key": "overview-sales-dist", "type": "distribution-chart", "dataSources": ["G-sales-status"],
                    "layout": {"order": 4, "span": 8},
                    "presentation": {"frame": {"title": "销售订单状态分布", "showTitle": True, "borderWidth": 1}},
                    "properties": {"groupBy": "status", "value": "count"},
                },
                {
                    "key": "overview-po-dist", "type": "distribution-chart", "dataSources": ["G-po-status"],
                    "layout": {"order": 5, "span": 8},
                    "presentation": {"frame": {"title": "采购订单状态分布", "showTitle": True, "borderWidth": 1}},
                    "properties": {"groupBy": "status", "value": "count"},
                },
                {
                    "key": "overview-sales-trend", "type": "time-series-chart", "dataSources": ["TB-sales-daily"],
                    "layout": {"order": 6, "span": 8},
                    "presentation": {"frame": {"title": "近 7 日开单趋势", "showTitle": True, "borderWidth": 1}},
                    "properties": {
                        "timeField": "createdAt",
                        "metrics": [{"field": "id", "label": "日销售单数", "precision": 0}],
                        "connectNulls": False,
                    },
                },
                {
                    "key": "overview-todos", "type": "instance-todos", "dataSources": [],
                    "layout": {"order": 7, "span": 8},
                    "properties": {"title": "待分款 / 待验货 / 负库存待办", "defaultStatus": "pending", "pageSize": 20, "unauthorizedBehavior": "placeholder"},
                },
                {
                    "key": "overview-counters", "type": "instance-counters", "dataSources": [],
                    "layout": {"order": 8, "span": 8},
                    "properties": {"title": "销售开单累加器", "owner": "clearLedger.salesOrder.count", "unauthorizedBehavior": "placeholder"},
                },
                {
                    "key": "overview-audit-logs", "type": "record-audit-log", "dataSources": [],
                    "layout": {"order": 9, "span": 8},
                    "properties": {"title": "最近账务操作日志", "pageSize": 20, "unauthorizedBehavior": "placeholder"},
                },
            ],
            "description": "清账核心进销存经营工作台（支持指标下钻至对应业务台）",
        },
        # 1920x1080 dark command screen
        {
            "key": "screen", "title": "经营大屏", "routes": ["/screen"], "navigation": True,
            "layout": {"type": "screen", "columns": 24, "gap": 16, "width": 1920, "height": 1080, "scaleMode": "proportional-fit", "theme": "dark", "narrowMode": "flow"},
            "routeParameters": [],
            "appearance": {"background": {"color": "#0F172A", "image": {"mode": "asset", "assetKey": "appearance-screen"}}},
            "presentationDefaults": {"background": {"color": "#1E293BE6"}, "borderWidth": 1},
            "components": [
                {
                    "key": "screen-inv", "type": "metric-group", "dataSources": ["A-inventory"],
                    "layout": {"order": 1, "span": 10},
                    "presentation": {
                        "frame": {"title": "全仓库存态势", "showTitle": True, "borderWidth": 1, "background": {"image": {"mode": "asset", "assetKey": "appearance-screen-component", "size": "contain", "repeat": "repeat"}}},
                        "metrics": {
                            "itemLabels": {"skuBalanceCount": "SKU 条目", "onHandSum": "正品实存", "availableSum": "可用库存", "negativeDebtSum": "负库存挂账", "defectiveSum": "残次隔离", "inTransitSum": "采购在途"},
                            "itemUnits": {"skuBalanceCount": "条", "onHandSum": "件", "availableSum": "件", "negativeDebtSum": "件", "defectiveSum": "件", "inTransitSum": "件"},
                            "itemTones": {"skuBalanceCount": "primary", "onHandSum": "success", "availableSum": "primary", "negativeDebtSum": "danger", "defectiveSum": "warning", "inTransitSum": "default"},
                        },
                    },
                    "properties": {"metrics": ["skuBalanceCount", "onHandSum", "availableSum", "negativeDebtSum", "defectiveSum", "inTransitSum"]},
                },
                {
                    "key": "screen-sales", "type": "metric-group", "dataSources": ["A-sales"],
                    "layout": {"order": 2, "span": 8},
                    "presentation": {
                        "frame": {"title": "销售实时汇总", "showTitle": True, "borderWidth": 1, "background": {"image": {"mode": "asset", "assetKey": "appearance-screen-component", "size": "contain", "repeat": "repeat"}}},
                        "metrics": {
                            "itemLabels": {"salesCount": "销售单数", "salesGrossSum": "折前总额", "salesSettledSum": "已核销"},
                            "itemUnits": {"salesCount": "单", "salesGrossSum": "元", "salesSettledSum": "元"},
                            "itemScales": {"salesGrossSum": 100, "salesSettledSum": 100},
                            "itemPrecisions": {"salesGrossSum": 2, "salesSettledSum": 2},
                            "itemTones": {"salesCount": "primary", "salesGrossSum": "success", "salesSettledSum": "primary"},
                        },
                    },
                    "properties": {"metrics": ["salesCount", "salesGrossSum", "salesSettledSum"]},
                },
                {
                    "key": "screen-po", "type": "metric-group", "dataSources": ["A-purchases"],
                    "layout": {"order": 3, "span": 6},
                    "presentation": {
                        "frame": {"title": "采购实时汇总", "showTitle": True, "borderWidth": 1, "background": {"image": {"mode": "asset", "assetKey": "appearance-screen-component", "size": "contain", "repeat": "repeat"}}},
                        "metrics": {
                            "itemLabels": {"poCount": "采购单数", "poTotalSum": "采购总额"},
                            "itemUnits": {"poCount": "单", "poTotalSum": "元"},
                            "itemScales": {"poTotalSum": 100},
                            "itemPrecisions": {"poTotalSum": 2},
                            "itemTones": {"poCount": "primary", "poTotalSum": "warning"},
                        },
                    },
                    "properties": {"metrics": ["poCount", "poTotalSum"]},
                },
                {
                    "key": "screen-sales-dist", "type": "distribution-chart", "dataSources": ["G-sales-status"],
                    "layout": {"order": 4, "span": 8},
                    "presentation": {"frame": {"title": "销售状态分布", "showTitle": True, "borderWidth": 1, "background": {"image": {"mode": "asset", "assetKey": "appearance-screen-component", "size": "contain", "repeat": "repeat"}}}},
                    "properties": {"groupBy": "status", "value": "count"},
                },
                {
                    "key": "screen-po-dist", "type": "distribution-chart", "dataSources": ["G-po-status"],
                    "layout": {"order": 5, "span": 8},
                    "presentation": {"frame": {"title": "采购状态分布", "showTitle": True, "borderWidth": 1, "background": {"image": {"mode": "asset", "assetKey": "appearance-screen-component", "size": "contain", "repeat": "repeat"}}}},
                    "properties": {"groupBy": "status", "value": "count"},
                },
                {
                    "key": "screen-as-dist", "type": "distribution-chart", "dataSources": ["G-as-status"],
                    "layout": {"order": 6, "span": 8},
                    "presentation": {"frame": {"title": "售后货态分布", "showTitle": True, "borderWidth": 1, "background": {"image": {"mode": "asset", "assetKey": "appearance-screen-component", "size": "contain", "repeat": "repeat"}}}},
                    "properties": {"groupBy": "goodsStatus", "value": "count"},
                },
                {
                    "key": "screen-ledger-trend", "type": "time-series-chart", "dataSources": ["TB-ledger-daily"],
                    "layout": {"order": 7, "span": 12},
                    "presentation": {"frame": {"title": "库存流水日变动趋势", "showTitle": True, "borderWidth": 1, "background": {"image": {"mode": "asset", "assetKey": "appearance-screen-component", "size": "contain", "repeat": "repeat"}}}},
                    "properties": {
                        "timeField": "createdAt",
                        "metrics": [{"field": "id", "label": "流水笔数", "precision": 0}],
                        "connectNulls": False,
                    },
                },
                {
                    "key": "screen-sales-trend", "type": "time-series-chart", "dataSources": ["TB-sales-daily"],
                    "layout": {"order": 8, "span": 12},
                    "presentation": {"frame": {"title": "销售日开单与金额趋势", "showTitle": True, "borderWidth": 1, "background": {"image": {"mode": "asset", "assetKey": "appearance-screen-component", "size": "contain", "repeat": "repeat"}}}},
                    "properties": {
                        "timeField": "createdAt",
                        "metrics": [
                            {"field": "id", "label": "日销售单数", "precision": 0},
                            {"field": "grossAmountCents", "label": "日折前金额(分)", "precision": 0},
                        ],
                        "connectNulls": False,
                    },
                },
            ],
            "description": "1920x1080 深色经营大屏",
        },
        # === 2. 销售与履约 ===
        {
            "key": "sales", "title": "销售开单台", "routes": ["/sales"], "navigation": True,
            "layout": {"type": "table-and-kanban", "columns": 24, "gap": 16}, "routeParameters": [],
            "components": [
                store_selector("so-store-selector"),
                table_comp(
                    "so-table", "salesOrder", "R-salesOrder-board",
                    ["soNo", "storeId", "warehouseId", "customerId", "bizDate", "grossAmountCents", "headerDiscountCents", "settledCents", "status"],
                    order=1, span=24,
                    acts=["salesOrder.preview-quote", "salesOrder.park", "salesOrder.confirm", "salesOrder.mark-partial-shipped", "salesOrder.mark-shipped", "salesOrder.complete", "salesOrder.cancel"],
                    create_page="so-create", detail_page="so-detail",
                    selection_from="so-store-selector", relation_field="storeId",
                    cents=[("grossAmountCents", "折前总额"), ("headerDiscountCents", "整单优惠"), ("settledCents", "已核销")],
                ),
                {
                    "key": "so-board", "type": "grouped-board", "dataSources": ["R-salesOrder-board", "G-sales-board"],
                    "layout": {"order": 2, "span": 24},
                    "properties": {
                        "selectionFrom": "so-store-selector", "relationField": "storeId",
                        "groupField": "status", "groups": ["draft", "parked", "confirmed", "partial_shipped", "shipped", "completed", "cancelled"],
                        "independentCursorPerGroup": True, "dragToUpdate": False,
                        "actions": ["salesOrder.preview-quote", "salesOrder.park", "salesOrder.confirm", "salesOrder.mark-partial-shipped", "salesOrder.mark-shipped", "salesOrder.complete", "salesOrder.cancel"],
                    },
                    "presentation": {
                        "board": {
                            "columns": 4, "minWidth": 220, "itemView": "cards",
                            "cardTitleField": "soNo", "cardFields": ["customerId", "bizDate", "grossAmountCents"],
                            "groupLabels": {"draft": "草稿", "parked": "挂单", "confirmed": "已占货", "partial_shipped": "部分发货", "shipped": "已发货", "completed": "已完结", "cancelled": "已取消"},
                            "hideEmptyGroups": False,
                        }
                    },
                },
            ],
            "description": "按门店筛选销售订单表格与状态看板",
        },
        detail_page(
            "so-detail", "销售单详情", "salesOrder", "D-salesOrder",
            ["soNo", "storeId", "warehouseId", "customerId", "orderSource", "splitShipPolicy", "bizDate", "grossAmountCents", "headerDiscountCents", "settledCents", "shipContactName", "shipPhone", "shipFullAddress", "shipNote", "status"],
            ["salesOrder.preview-quote", "salesOrder.park", "salesOrder.confirm", "salesOrder.mark-partial-shipped", "salesOrder.mark-shipped", "salesOrder.complete", "salesOrder.cancel"],
            [
                {
                    "key": "related-so-lines", "ds": "R-salesLine", "entity": "salesLine", "relationField": "salesOrderId",
                    "cents": [("dealPriceCents", "成交单价"), ("lineSubtotalCents", "折前小计"), ("allocatedNetCents", "分摊净额")],
                    "inlineEdit": {"enabled": True, "fields": ["lineKey", "skuId", "qty", "listPriceCents", "dealPriceCents", "isGift", "isDropship"], "parentStateField": "status", "editableParentStates": ["draft", "parked"], "allowCreate": True},
                },
            ],
            [("grossAmountCents", "折前总额"), ("headerDiscountCents", "整单优惠"), ("settledCents", "已核销")],
        ),
        create_form_page("so-create", "新建销售单", "salesOrder", ["O-store", "O-warehouse", "O-party"], [{"title": "基本与地址快照", "fields": ["storeId", "warehouseId", "customerId", "orderSource", "splitShipPolicy", "bizDate", "headerDiscountCents", "shipContactName", "shipPhone", "shipFullAddress", "shipNote"]}], readonly_fields=["version", "soNo", "status"], pres=cents_presentation([("headerDiscountCents", "整单优惠")])),
        {
            "key": "shipments", "title": "打包与出库", "routes": ["/shipments"], "navigation": True,
            "layout": {"type": "responsive-grid", "columns": 24, "gap": 16}, "routeParameters": [],
            "components": [
                table_comp(
                    "shipments-table", "shipment", "R-shipment",
                    ["shipmentNo", "storeId", "warehouseId", "carrier", "trackingNo", "bizDate", "status"],
                    order=1, span=24,
                    acts=["shipment.pack", "shipment.dispatch", "shipment.sign"],
                    create_page="shipment-create", detail_page="shipment-detail",
                    frame_title="出库包裹管理",
                ),
                table_comp(
                    "print-snapshots-table", "printSnapshot", "R-printSnapshot",
                    ["snapshotNo", "refType", "refCode", "templateType"],
                    order=2, span=24, readonly=True,
                    frame_title="出库打印快照（只读补打凭据）",
                ),
            ],
            "description": "出库包裹打包、拆合包发货与只读打印快照补打凭据",
        },
        detail_page(
            "shipment-detail", "包裹详情", "shipment", "D-shipment",
            ["shipmentNo", "storeId", "warehouseId", "carrier", "trackingNo", "estFreightCents", "actualFreightCents", "freightPayer", "isDropship", "bizDate", "status"],
            ["shipment.pack", "shipment.dispatch", "shipment.sign"],
            [
                {
                    "key": "related-shipment-items", "ds": "R-shipmentItem", "entity": "shipmentItem", "relationField": "shipmentId",
                    "inlineEdit": {"enabled": True, "fields": ["itemKey", "salesLineId", "qty"], "parentStateField": "status", "editableParentStates": ["picking"], "allowCreate": True},
                },
            ],
            [("estFreightCents", "预估运费"), ("actualFreightCents", "实付运费")],
        ),
        create_form_page("shipment-create", "新建出库包裹", "shipment", ["O-store", "O-warehouse"], [{"title": "包裹信息", "fields": ["storeId", "warehouseId", "carrier", "trackingNo", "estFreightCents", "actualFreightCents", "freightPayer", "isDropship", "bizDate"]}], readonly_fields=["version", "shipmentNo", "status"], pres=cents_presentation([("estFreightCents", "预估运费"), ("actualFreightCents", "实付运费")])),
        simple_table_page("after-sales", "售后退换台", "afterSalesOrder", "R-afterSalesOrder", ["asNo", "originSalesOrderId", "afterSalesType", "bizDate", "goodsStatus", "financeStatus", "internalOffsetCents", "refundDueCents", "refundPaidCents"], ["afterSalesOrder.await-return", "afterSalesOrder.inspect-goods", "afterSalesOrder.close"], detail_page="as-detail", create_page="as-create", cents=[("internalOffsetCents", "换货抵扣"), ("refundDueCents", "应退净额"), ("refundPaidCents", "实退金额")]),
        detail_page(
            "as-detail", "售后单详情", "afterSalesOrder", "D-afterSalesOrder",
            ["asNo", "storeId", "warehouseId", "originSalesOrderId", "afterSalesType", "bizDate", "goodsStatus", "financeStatus", "internalOffsetCents", "refundDueCents", "refundPaidCents", "requireReceiveFirst"],
            ["afterSalesOrder.await-return", "afterSalesOrder.inspect-goods", "afterSalesOrder.close"],
            [
                {
                    "key": "related-as-lines", "ds": "R-afterSaleLine", "entity": "afterSaleLine", "relationField": "afterSalesOrderId",
                    "cents": [("unitRefundCents", "退换单价"), ("lineRefundCents", "行退换额")],
                    "inlineEdit": {"enabled": True, "fields": ["lineKey", "direction", "originSalesLineId", "skuId", "qty", "unitRefundCents", "inspectCondition"], "parentStateField": "goodsStatus", "editableParentStates": ["requested", "awaiting_return"], "allowCreate": True},
                },
            ],
            [("internalOffsetCents", "换货抵扣"), ("refundDueCents", "应退净额"), ("refundPaidCents", "实退金额")],
        ),
        create_form_page("as-create", "新建售后单", "afterSalesOrder", ["O-store", "O-warehouse", "O-salesOrder"], [{"title": "售后申请", "fields": ["storeId", "warehouseId", "originSalesOrderId", "afterSalesType", "bizDate", "requireReceiveFirst"]}], readonly_fields=["version", "asNo", "goodsStatus", "financeStatus"]),
        # === 3. 采购与库存 ===
        {
            "key": "purchases", "title": "采购订货台", "routes": ["/purchases"], "navigation": True,
            "layout": {"type": "table-and-kanban", "columns": 24, "gap": 16}, "routeParameters": [],
            "components": [
                store_selector("po-store-selector"),
                table_comp(
                    "po-table", "purchaseOrder", "R-purchaseOrder-board",
                    ["poNo", "storeId", "warehouseId", "supplierId", "orderType", "bizDate", "totalAmountCents", "settledCents", "status"],
                    order=1, span=24,
                    acts=["purchaseOrder.confirm", "purchaseOrder.close", "purchaseOrder.cancel"],
                    create_page="po-create", detail_page="po-detail",
                    selection_from="po-store-selector", relation_field="storeId",
                    cents=[("totalAmountCents", "确认总额"), ("settledCents", "已核销")],
                ),
                {
                    "key": "po-board", "type": "grouped-board", "dataSources": ["R-purchaseOrder-board", "G-po-board"],
                    "layout": {"order": 2, "span": 24},
                    "properties": {
                        "selectionFrom": "po-store-selector", "relationField": "storeId",
                        "groupField": "status", "groups": ["draft", "confirmed", "closed", "cancelled"],
                        "independentCursorPerGroup": True, "dragToUpdate": False,
                        "actions": ["purchaseOrder.confirm", "purchaseOrder.close", "purchaseOrder.cancel"],
                    },
                    "presentation": {
                        "board": {
                            "columns": 4, "minWidth": 220, "itemView": "cards",
                            "cardTitleField": "poNo", "cardFields": ["supplierId", "bizDate", "totalAmountCents"],
                            "groupLabels": {"draft": "草稿", "confirmed": "已确认", "closed": "已结单", "cancelled": "已取消"},
                            "hideEmptyGroups": False,
                        }
                    },
                },
            ],
            "description": "按门店筛选采购订单表格与状态看板",
        },
        detail_page(
            "po-detail", "采购单详情", "purchaseOrder", "D-purchaseOrder",
            ["poNo", "storeId", "warehouseId", "supplierId", "orderType", "paymentTerms", "bizDate", "totalAmountCents", "settledCents", "status"],
            ["purchaseOrder.confirm", "purchaseOrder.close", "purchaseOrder.cancel"],
            [
                {
                    "key": "related-po-lines", "ds": "R-purchaseLine", "entity": "purchaseLine", "relationField": "purchaseOrderId",
                    "actions": ["purchaseLine.patch-unit-price"],
                    "cents": [("unitPriceCents", "进价"), ("lineAmountCents", "行金额")],
                    "inlineEdit": {"enabled": True, "fields": ["lineKey", "lineMode", "skuId", "description", "orderedQty", "unitPriceCents", "costStatus"], "parentStateField": "status", "editableParentStates": ["draft"], "allowCreate": True},
                },
            ],
            [("totalAmountCents", "确认总额"), ("settledCents", "已核销")],
        ),
        create_form_page("po-create", "新建采购单", "purchaseOrder", ["O-store", "O-warehouse", "O-party"], [{"title": "采购单头", "fields": ["storeId", "warehouseId", "supplierId", "orderType", "paymentTerms", "bizDate"]}], readonly_fields=["version", "poNo", "status"]),
        {
            "key": "receipts", "title": "到货分款与补价", "routes": ["/receipts"], "navigation": True,
            "layout": {"type": "responsive-grid", "columns": 24, "gap": 16}, "routeParameters": [],
            "components": [
                table_comp(
                    "receipts-table", "receiptBatch", "R-receiptBatch",
                    ["batchNo", "purchaseOrderId", "storeId", "warehouseId", "actualArrivedQty", "bizDate", "status"],
                    order=1, span=24,
                    acts=["receiptBatch.allocate", "receiptBatch.close-batch"],
                    create_page="receipt-create", detail_page="receipt-detail",
                    frame_title="收货批次与整批分款",
                ),
                table_comp(
                    "pending-price-lines-table", "purchaseLine", "R-purchaseLine",
                    ["lineKey", "purchaseOrderId", "lineMode", "skuId", "orderedQty", "receivedQty", "unitPriceCents", "lineAmountCents", "costStatus"],
                    order=2, span=24,
                    acts=["purchaseLine.patch-unit-price"],
                    cents=[("unitPriceCents", "进价"), ("lineAmountCents", "行金额")],
                    frame_title="采购明细与待补进价池",
                ),
            ],
            "description": "到货整批分款验收与先收货后补进价（策略 B）",
        },
        detail_page(
            "receipt-detail", "收货批次详情", "receiptBatch", "D-receiptBatch",
            ["batchNo", "purchaseOrderId", "storeId", "warehouseId", "actualArrivedQty", "bizDate", "status"],
            ["receiptBatch.allocate", "receiptBatch.close-batch"],
            [
                {
                    "key": "related-allocs", "ds": "R-receiptAllocation", "entity": "receiptAllocation", "relationField": "receiptBatchId",
                    "cents": [("unitCostCents", "单位成本")],
                    "inlineEdit": {
                        "enabled": True,
                        "fields": ["allocKey", "purchaseLineId", "spuId", "skuId", "allocStatus", "qty", "unitCostCents"],
                        "parentStateField": "status",
                        "editableParentStates": ["open", "partial"],
                        "allowCreate": True,
                        "optionCascades": sku_cascade,
                    },
                },
            ],
        ),
        create_form_page("receipt-create", "新建收货批次", "receiptBatch", ["O-purchaseOrder", "O-store", "O-warehouse"], [{"title": "收货信息", "fields": ["purchaseOrderId", "storeId", "warehouseId", "actualArrivedQty", "bizDate"]}], readonly_fields=["version", "batchNo", "status"]),
        {
            "key": "inventory", "title": "库存与成本台账", "routes": ["/inventory"], "navigation": True,
            "layout": {"type": "responsive-grid", "columns": 24, "gap": 16}, "routeParameters": [],
            "toolbarActions": ["audit-ledger-health"],
            "components": [
                table_comp(
                    "inventory-table", "inventoryBalance", "R-inventoryBalance",
                    ["balanceKey", "warehouseId", "skuId", "binCode", "onHandGood", "reservedQty", "availableQty", "defectiveQty", "negativeDebtQty", "costStatus", "status"],
                    order=1, span=24,
                    acts=["inventoryBalance.inspect-matrix"],
                    extra_thresholds={"negativeDebtQty": [{"min": 1, "tone": "danger", "label": "负库存欠货"}]},
                    frame_title="11 维多态库存余额",
                ),
                table_comp(
                    "ledgers-table", "inventoryLedger", "R-inventoryLedger",
                    ["ledgerNo", "warehouseId", "skuId", "bucket", "deltaQty", "balanceAfter", "refType", "refCode", "bizDate"],
                    order=2, span=24, readonly=True,
                    frame_title="不可变库存流水",
                ),
                table_comp(
                    "costs-table", "skuCostLedger", "R-skuCostLedger",
                    ["entryNo", "warehouseId", "skuId", "costStatus", "unitCostCents", "movingAvgCostCents", "adjustmentDeltaCents", "refCode", "bizDate"],
                    order=3, span=24, readonly=True,
                    cents=[("unitCostCents", "批次单价"), ("movingAvgCostCents", "移动加权价"), ("adjustmentDeltaCents", "差异调整额")],
                    frame_title="SKU 成本与补价差异台账",
                ),
            ],
            "description": "同页聚合 11 维库存余额、不可变库存流水与 SKU 成本台账，支持多条件筛选与一键账实健康巡检",
        },
        simple_table_page("opening", "期初建账", "openingStockBatch", "R-openingStockBatch", ["batchNo", "storeId", "warehouseId", "bizDate", "status"], ["openingStockBatch.commit", "openingStockBatch.cancel"], detail_page="opening-detail", create_page="opening-create"),
        detail_page(
            "opening-detail", "期初批次详情", "openingStockBatch", "D-openingStockBatch",
            ["batchNo", "storeId", "warehouseId", "bizDate", "notes", "status"],
            ["openingStockBatch.commit", "openingStockBatch.cancel"],
            [
                {
                    "key": "related-opening-lines", "ds": "R-openingStockLine", "entity": "openingStockLine", "relationField": "batchId",
                    "cents": [("unitCostCents", "期初单位成本")],
                    "inlineEdit": {"enabled": True, "fields": ["lineKey", "skuId", "binCode", "qty", "unitCostCents"], "parentStateField": "status", "editableParentStates": ["draft"], "allowCreate": True},
                },
            ],
        ),
        create_form_page("opening-create", "新建期初批次", "openingStockBatch", ["O-store", "O-warehouse"], [{"title": "批次信息", "fields": ["storeId", "warehouseId", "bizDate", "notes"]}], readonly_fields=["version", "batchNo", "status"]),
        # === 4. 资金与往来 ===
        {
            "key": "payments", "title": "收付款与锁账期", "routes": ["/payments"], "navigation": True,
            "layout": {"type": "responsive-grid", "columns": 24, "gap": 16}, "routeParameters": [],
            "components": [
                table_comp(
                    "payments-table", "paymentVoucher", "R-paymentVoucher",
                    ["voucherNo", "storeId", "partyId", "direction", "channel", "amountCents", "unallocatedCents", "bizDate", "status"],
                    order=1, span=24,
                    acts=["paymentVoucher.confirm", "paymentVoucher.reverse"],
                    create_page="pay-create", detail_page="pay-detail",
                    cents=[("amountCents", "凭证金额"), ("unallocatedCents", "未分配额")],
                    frame_title="人工收付款凭证",
                ),
                table_comp(
                    "periods-table", "accountingPeriod", "R-accountingPeriod",
                    ["periodKey", "storeId", "lockBeforeDate", "status"],
                    order=2, span=24,
                    acts=["accountingPeriod.lock", "accountingPeriod.unlock"],
                    create_page="period-create",
                    frame_title="财务锁账期管理",
                ),
            ],
            "description": "人工收付款核销红冲与财务锁账期统一管理",
        },
        detail_page(
            "pay-detail", "收付款凭证详情", "paymentVoucher", "D-paymentVoucher",
            ["voucherNo", "storeId", "partyId", "direction", "channel", "amountCents", "unallocatedCents", "bizDate", "evidenceUri", "externalPayRef", "status"],
            ["paymentVoucher.confirm", "paymentVoucher.reverse"],
            [
                {
                    "key": "related-settlements", "ds": "R-arApSettlement", "entity": "arApSettlement", "relationField": "voucherId",
                    "cents": [("settledCents", "核销金额")],
                    "inlineEdit": {"enabled": True, "fields": ["settlementNo", "targetType", "salesOrderId", "purchaseOrderId", "afterSalesOrderId", "settledCents", "bizDate"], "parentStateField": "status", "editableParentStates": ["draft"], "allowCreate": True},
                },
            ],
            [("amountCents", "凭证金额"), ("unallocatedCents", "未分配额")],
        ),
        create_form_page("pay-create", "新建收付款凭证", "paymentVoucher", ["O-store", "O-party"], [{"title": "凭证信息", "fields": ["storeId", "partyId", "direction", "channel", "amountCents", "bizDate", "evidenceUri", "externalPayRef"]}], readonly_fields=["version", "voucherNo", "status"], pres=cents_presentation([("amountCents", "凭证金额")])),
        create_form_page("period-create", "新建财务账期", "accountingPeriod", ["O-store"], [{"title": "账期信息", "fields": ["periodKey", "storeId"]}], readonly_fields=["version", "status", "lockBeforeDate"]),
        simple_table_page("parties", "客户与供应商", "party", "R-party", ["partyCode", "partyType", "name", "phone", "priceTier", "settlementMode", "arBalanceCents", "apBalanceCents", "status"], ["party.disable", "party.enable"], detail_page="party-detail", create_page="party-form", editor_page="party-form", cents=[("arBalanceCents", "应收余额"), ("apBalanceCents", "应付余额")]),
        detail_page(
            "party-detail", "往来方详情", "party", "D-party",
            ["partyCode", "partyType", "name", "nickname", "phone", "phoneTail", "priceTier", "settlementMode", "arBalanceCents", "apBalanceCents", "status"],
            ["party.disable", "party.enable"],
            [
                {
                    "key": "related-addresses", "ds": "R-partyAddress", "entity": "partyAddress", "relationField": "partyId",
                    "inlineEdit": {"enabled": True, "fields": ["addressKey", "role", "contactName", "phone", "fullAddress", "isDefault"], "allowCreate": True, "allowUpdate": True},
                },
                {"key": "related-price-memory", "ds": "R-partyPriceMemory", "entity": "partyPriceMemory", "relationField": "partyId", "cents": [("lastUnitPriceCents", "最近成交价")]},
            ],
            [("arBalanceCents", "应收余额"), ("apBalanceCents", "应付余额")],
        ),
        edit_form_page("party-form", "往来方表单", "party", "D-party", [], [{"title": "基础信息", "fields": ["partyType", "name", "nickname", "phone", "phoneTail", "priceTier", "settlementMode"]}], readonly_fields=["version", "partyCode", "arBalanceCents", "apBalanceCents", "status"]),
        # === 5. 商品与配置 ===
        {
            "key": "styles", "title": "商品款式与色码", "routes": ["/styles"], "navigation": True,
            "layout": {"type": "responsive-grid", "columns": 24, "gap": 16}, "routeParameters": [],
            "components": [
                table_comp(
                    "styles-table", "spuStyle", "R-spuStyle",
                    ["styleCode", "name", "category", "season", "status"],
                    order=1, span=24,
                    acts=["spuStyle.archive", "spuStyle.restore"],
                    detail_page="style-detail", create_page="style-form", editor_page="style-form",
                    frame_title="商品款档案（SPU）",
                ),
                table_comp(
                    "skus-table", "skuItem", "R-skuItem",
                    ["skuCode", "spuId", "colorName", "sizeSystem", "sizeRaw", "barcode", "supplierSupplyStatus", "status"],
                    order=2, span=24,
                    acts=["skuItem.change-barcode"],
                    frame_title="全局色码 SKU 与条码快查",
                ),
            ],
            "description": "商品款档案管理与全局色码 SKU / 条码快查",
        },
        detail_page(
            "style-detail", "款详情", "spuStyle", "D-spuStyle",
            ["styleCode", "name", "category", "season", "fabric", "collar", "silhouette", "notes", "defaultSupplierId", "status"],
            ["spuStyle.archive", "spuStyle.restore"],
            [
                {
                    "key": "related-skus", "ds": "R-skuItem", "entity": "skuItem", "relationField": "spuId",
                    "actions": ["skuItem.change-barcode"],
                    "inlineEdit": {
                        "enabled": True,
                        "fields": ["colorName", "colorFamily", "sizeSystem", "sizeRaw", "sizeNorm", "unit", "barcode", "supplierSupplyStatus"],
                        "parentStateField": "status",
                        "editableParentStates": ["active"],
                        "allowCreate": True,
                        "allowUpdate": True,
                    },
                },
                {
                    "key": "related-aliases", "ds": "R-styleAlias", "entity": "styleAlias", "relationField": "spuId",
                    "actions": ["styleAlias.confirm", "styleAlias.disable"],
                    "inlineEdit": {"enabled": True, "fields": ["aliasKey", "skuId", "aliasText", "scope"], "allowCreate": True, "allowUpdate": True},
                },
                {"key": "related-media", "ds": "R-styleMediaEvidence", "entity": "styleMediaEvidence", "relationField": "spuId", "createPage": "media-form", "editorPage": "media-form", "createPrefill": ["spuId"]},
            ],
        ),
        edit_form_page("style-form", "款档案表单", "spuStyle", "D-spuStyle", ["O-party"], [{"title": "款式信息", "fields": ["name", "category", "season", "fabric", "collar", "silhouette", "notes", "defaultSupplierId"]}], readonly_fields=["version", "styleCode", "status"]),
        edit_form_page("media-form", "款图证据表单", "styleMediaEvidence", "D-styleMediaEvidence", ["O-spuStyle", "O-skuItem"], [{"title": "媒体证据", "fields": ["evidenceKey", "spuId", "skuId", "mediaType", "storageUri", "sha256", "isCover", "sourceRef"]}], prefill=["spuId"], cascades=sku_cascade),
        simple_table_page("prices", "批零价目表", "priceBook", "R-priceBook", ["priceKey", "storeId", "skuId", "priceTier", "amountCents", "minPackQty", "status"], create_page="price-form", editor_page="price-form", cents=[("amountCents", "价格")]),
        edit_form_page("price-form", "价目表单", "priceBook", "D-priceBook", ["O-store", "O-skuItem"], [{"title": "价格配置", "fields": ["priceKey", "storeId", "skuId", "priceTier", "amountCents", "minPackQty", "status"]}], pres=cents_presentation([("amountCents", "价格")])),
        {
            "key": "org-setup", "title": "门店与仓库配置", "routes": ["/org-setup"], "navigation": True,
            "layout": {"type": "responsive-grid", "columns": 24, "gap": 16}, "routeParameters": [],
            "components": [
                table_comp("org-stores-table", "store", "R-store", ["storeCode", "name", "storeType", "status"], order=1, span=12, readonly=True, frame_title="门店渠道"),
                {
                    "key": "org-store-detail", "type": "selected-entity-detail", "dataSources": ["R-store"],
                    "layout": {"order": 2, "span": 12},
                    "presentation": {
                        "frame": {"title": "门店详情与直编", "showTitle": True, "borderWidth": 1},
                        "summary": {"autoSelectFirst": True},
                    },
                    "properties": {"entity": f"{PKG_PATH}/store", "selectionFrom": "org-stores-table", "actions": ["store.create", "store.update"]},
                },
                table_comp("org-warehouses-table", "warehouse", "R-warehouse", ["warehouseCode", "name", "ledgerSeq", "status"], order=3, span=12, readonly=True, frame_title="实体仓库"),
                {
                    "key": "org-warehouse-detail", "type": "selected-entity-detail", "dataSources": ["R-warehouse"],
                    "layout": {"order": 4, "span": 12},
                    "presentation": {
                        "frame": {"title": "仓库详情与直编", "showTitle": True, "borderWidth": 1},
                        "summary": {"autoSelectFirst": True},
                    },
                    "properties": {"entity": f"{PKG_PATH}/warehouse", "selectionFrom": "org-warehouses-table", "actions": ["warehouse.create", "warehouse.update"]},
                },
                table_comp("org-bindings-table", "storeWarehouseBinding", "R-storeWarehouseBinding", ["bindingKey", "storeId", "warehouseId", "isDefault", "status"], order=5, span=12, create_page="binding-form", editor_page="binding-form", frame_title="仓店绑定关系"),
                table_comp("org-policies-table", "storePolicy", "R-storePolicy", ["policyKey", "storeId", "allowNegativeStock", "costMethod", "delayedPriceStrategy", "landedCostMode", "preferMemoryPrice", "enableDailyClosing"], order=6, span=12, create_page="policy-form", editor_page="policy-form", frame_title="门店业务策略"),
            ],
            "description": "门店渠道、实体仓库（同页选中直编）、仓店绑定与门店业务策略统一配置",
        },
        edit_form_page("binding-form", "仓店绑定表单", "storeWarehouseBinding", "D-storeWarehouseBinding", ["O-store", "O-warehouse"], [{"title": "绑定关系", "fields": ["bindingKey", "storeId", "warehouseId", "isDefault", "status"]}]),
        edit_form_page("policy-form", "门店策略表单", "storePolicy", "D-storePolicy", ["O-store"], [{"title": "策略配置", "fields": ["policyKey", "storeId", "allowNegativeStock", "costMethod", "delayedPriceStrategy", "landedCostMode", "preferMemoryPrice", "enableDailyClosing"]}]),
    ]

    navigation = [
        {"group": "经营驾驶舱", "children": ["overview", "screen"]},
        {"group": "销售与履约", "children": ["sales", "shipments", "after-sales"]},
        {"group": "采购与库存", "children": ["purchases", "receipts", "inventory", "opening"]},
        {"group": "资金与往来", "children": ["payments", "parties"]},
        {"group": "商品与配置", "children": ["styles", "prices", "org-setup"]},
    ]

    form_create_ents: set[str] = set()
    form_update_ents: set[str] = set()
    delete_ents: set[str] = set()
    for pg in pages:
        for comp in pg.get("components", []):
            ctype = comp.get("type")
            props = comp.get("properties") or {}
            epath = props.get("entity", "")
            if not epath:
                continue
            ename = epath.split("/")[-1]
            if ctype == "entity-form":
                mode = props.get("mode", "")
                rs = props.get("recordSource", "")
                if mode != "update":
                    form_create_ents.add(ename)
                if mode != "create" and rs:
                    form_update_ents.add(ename)
            elif ctype == "selected-entity-detail":
                for ak in props.get("actions", []):
                    if ak == f"{ename}.create":
                        form_create_ents.add(ename)
                    elif ak == f"{ename}.update":
                        form_update_ents.add(ename)
                    elif ak == f"{ename}.delete":
                        delete_ents.add(ename)
            elif ctype == "entity-summary":
                if f"{ename}.delete" in props.get("actions", []):
                    delete_ents.add(ename)

    actions_map: dict[str, list[str]] = {}
    for ent in entities:
        ename = ent["name"]
        wr_acts = [a["key"] for a in ent.get("writeRules", {}).get("actions", [])]
        caps = {c["key"]: c["enabled"] for c in ent["serviceExpose"]["capabilities"]}
        lst = []
        if caps.get("create") and ename in form_create_ents:
            lst.append("create")
        if caps.get("update") and ename in form_update_ents:
            lst.append("update")
        if caps.get("delete") and ename in delete_ents:
            lst.append("delete")
        lst.extend(wr_acts)
        if lst:
            actions_map[ename] = lst

    entity_views = {e["name"]: build_entity_view(e) for e in sorted(entities, key=lambda x: x["name"])}
    pages_index = {
        "schemaVersion": "magic.application-ui/v1",
        "applicationKey": APP_KEY,
        "applicationUuid": APP_UUID,
        "modelRevision": MODEL_REVISION,
        "defaultPage": "overview",
        "timezone": "Asia/Shanghai",
        "navigationMode": "tree",
        "navigation": navigation,
        "pages": [{"key": pg["key"], "path": f"pages/{pg['key']}.json"} for pg in pages],
        "dataSources": [{"key": ds["key"], "path": f"data-sources/{ds['key']}.json"} for ds in data_sources],
        "entityViews": [{"entity": f"{PKG_PATH}/{ename}", "path": f"entity-views/{ename}.json"} for ename in sorted(entity_views)],
        "statistics": {},
        "actions": actions_map,
        "appActions": ["audit-ledger-health"],
        "screen": {"width": 1920, "height": 1080, "scaling": "proportional-fit", "allowFullscreen": True},
        "limits": {
            "defaultPageSize": 20,
            "maxPageSize": 100,
            "maxTrendDays": 31,
            "maxHourlyBuckets": 744,
            "maxSelectedDevices": 50,
            "maxTrendPoints": 5000,
            "maxTreeNodes": 1000,
            "treeLevels": 6,
        },
    }

    return {
        "index": pages_index,
        "pages": pages,
        "dataSources": data_sources,
        "entityViews": entity_views,
    }


def write_pages_multifile(base_dir: Path, pages_bundle: dict[str, Any], *, compact: bool) -> dict[str, str]:
    if base_dir.exists():
        shutil.rmtree(base_dir)
    (base_dir / "pages").mkdir(parents=True, exist_ok=True)
    (base_dir / "data-sources").mkdir(parents=True, exist_ok=True)
    (base_dir / "entity-views").mkdir(parents=True, exist_ok=True)

    def dump(obj: Any) -> bytes:
        return compact_json(obj) if compact else pretty_json(obj).encode("utf-8")

    hashes: dict[str, str] = {}
    idx_bytes = dump(pages_bundle["index"])
    (base_dir / "index.json").write_bytes(idx_bytes)
    hashes["application/pages/index.json"] = sha256_bytes(idx_bytes)

    for pg in pages_bundle["pages"]:
        rel = f"pages/{pg['key']}.json"
        b = dump(pg)
        (base_dir / rel).write_bytes(b)
        hashes[f"application/pages/{rel}"] = sha256_bytes(b)
    for ds in pages_bundle["dataSources"]:
        rel = f"data-sources/{ds['key']}.json"
        b = dump(ds)
        (base_dir / rel).write_bytes(b)
        hashes[f"application/pages/{rel}"] = sha256_bytes(b)
    for ename in sorted(pages_bundle["entityViews"]):
        rel = f"entity-views/{ename}.json"
        b = dump(pages_bundle["entityViews"][ename])
        (base_dir / rel).write_bytes(b)
        hashes[f"application/pages/{rel}"] = sha256_bytes(b)
    return hashes


def build_package(metadata: dict[str, Any], entities: list[dict[str, Any]], pages_bundle: dict[str, Any], blocks_index: dict[str, Any], assets_index: dict[str, Any]) -> dict[str, Any]:
    if UNPACKED_DIR.exists():
        shutil.rmtree(UNPACKED_DIR)
    (UNPACKED_DIR / "application" / "entities").mkdir(parents=True, exist_ok=True)
    (UNPACKED_DIR / "application" / "blocks").mkdir(parents=True, exist_ok=True)
    (UNPACKED_DIR / "assets").mkdir(parents=True, exist_ok=True)

    # Write compact JSON files to unpacked
    (UNPACKED_DIR / "application" / "metadata.json").write_bytes(compact_json(metadata))
    ent_entries = []
    for ent in sorted(entities, key=lambda x: x["name"]):
        rel = f"application/entities/{ent['name']}.json"
        (UNPACKED_DIR / rel).write_bytes(compact_json(ent))
        ent_entries.append({"key": f"{PKG_PATH}/{ent['name']}", "path": rel})
    page_hashes = write_pages_multifile(UNPACKED_DIR / "application" / "pages", pages_bundle, compact=True)
    (UNPACKED_DIR / "application" / "blocks" / "index.json").write_bytes(compact_json(blocks_index))

    # Copy function block files
    fb_hashes: dict[str, str] = {}
    for _, rel_def in sorted(BLOCK_DEFS, key=lambda x: x[1]):
        bdir = Path(rel_def).parent
        src_bdir = BLK_DIR / bdir
        dst_bdir = UNPACKED_DIR / "application" / "blocks" / bdir
        dst_bdir.mkdir(parents=True, exist_ok=True)
        for p in sorted(src_bdir.iterdir()):
            if p.is_file():
                data = p.read_bytes()
                (dst_bdir / p.name).write_bytes(data)
                fb_rel = f"application/blocks/{bdir.as_posix()}/{p.name}"
                fb_hashes[fb_rel] = sha256_bytes(data)

    # Copy assets
    (UNPACKED_DIR / "assets" / "index.json").write_bytes(compact_json(assets_index))
    for af in assets_index["files"]:
        src = DEF_DIR / af["path"]
        dst = UNPACKED_DIR / af["path"]
        dst.write_bytes(src.read_bytes())

    # Compute digests
    page_digest = sha256_bytes(compact_json(dict(sorted(page_hashes.items()))))
    fb_digest = sha256_bytes(compact_json(dict(sorted(fb_hashes.items()))))
    model_payload = {
        "runtimeType": "model-driven",
        "application": metadata,
        "entities": sorted(entities, key=lambda x: x["name"]),
        "pages": dict(sorted(page_hashes.items())),
        "functionBlocks": dict(sorted(fb_hashes.items())),
    }
    model_digest = sha256_bytes(compact_json(model_payload))
    artifact_digest = model_digest

    # Build checksums.json (all files in unpacked except checksums.json and package.json)
    checksum_files = []
    for p in sorted(UNPACKED_DIR.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(UNPACKED_DIR).as_posix()
        data = p.read_bytes()
        checksum_files.append({"path": rel, "size": len(data), "digest": sha256_bytes(data)})

    package_manifest = {
        "apiVersion": "magic.model-package/v1",
        "kind": "ApplicationModelPackage",
        "runtimeType": "model-driven",
        "application": {
            "uuid": APP_UUID,
            "key": APP_KEY,
            "displayName": APP_SHOW_NAME,
            "version": BUSINESS_VERSION,
            "modelRevision": MODEL_REVISION,
        },
        "content": {
            "application": "application/metadata.json",
            "entities": ent_entries,
            "checksums": "checksums.json",
            "modelDigest": model_digest,
            "artifactDigest": artifact_digest,
            "pages": "application/pages/index.json",
            "functionBlocks": "application/blocks/index.json",
            "pageDigest": page_digest,
            "functionBlocksDigest": fb_digest,
            "assets": "assets/index.json",
        },
        "requirements": [
            {"kind": "ui-contract", "key": "magic.application-ui", "version": "v1"},
            {"kind": "function-block-contract", "key": "magic.application-function-blocks", "version": "v1"},
        ],
    }

    pkg_json_bytes = compact_json(package_manifest)
    (UNPACKED_DIR / "package.json").write_bytes(pkg_json_bytes)
    checksum_files.append({"path": "package.json", "size": len(pkg_json_bytes), "digest": sha256_bytes(pkg_json_bytes)})
    checksum_files.sort(key=lambda x: x["path"])
    checksums_obj = {"apiVersion": "magic.checksums/v1", "files": checksum_files}
    (UNPACKED_DIR / "checksums.json").write_bytes(compact_json(checksums_obj))

    package_digest = sha256_bytes(compact_json({"manifest": package_manifest, "checksums": checksums_obj}))

    # Build deterministic ZIP
    zip_path = PKG_DIR / "package.zip"
    fixed_dt = (2026, 1, 1, 0, 0, 0)
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for p in sorted(UNPACKED_DIR.rglob("*")):
            if not p.is_file():
                continue
            rel = p.relative_to(UNPACKED_DIR).as_posix()
            zi = zipfile.ZipInfo(filename=rel, date_time=fixed_dt)
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = 0o644 << 16
            zf.writestr(zi, p.read_bytes())

    zip_bytes = zip_path.read_bytes()
    transport_digest = sha256_bytes(zip_bytes)
    (PKG_DIR / "SHA256SUMS").write_text(f"{hashlib.sha256(zip_bytes).hexdigest()}  package.zip\n", encoding="utf-8")

    # sourceSHA256 map across definition/
    source_hashes = {}
    for p in sorted(DEF_DIR.rglob("*")):
        if p.is_file():
            rel = p.relative_to(ROOT).as_posix()
            source_hashes[rel] = hashlib.sha256(p.read_bytes()).hexdigest()

    field_count = sum(len(e["fields"]) for e in entities)
    checks = {
        "schemaVersion": "clearledger.source-check/v1",
        "applicationKey": APP_KEY,
        "applicationUuid": APP_UUID,
        "businessVersion": BUSINESS_VERSION,
        "packageModelRevision": MODEL_REVISION,
        "entityCount": len(entities),
        "fieldCount": field_count,
        "entityActionCount": len(metadata["authorization"]["entityActions"]),
        "appActionCount": len(metadata["authorization"]["appActions"]),
        "functionBlockCount": len(BLOCK_DEFS),
        "pageCount": len(pages_bundle["pages"]),
        "dataSourceCount": len(pages_bundle["dataSources"]),
        "assetCount": len(assets_index["files"]),
        "templateCount": len(metadata["authorization"]["templates"]),
        "navigationMode": "tree",
        "deterministicBuild": True,
        "modelDigest": model_digest,
        "artifactDigest": artifact_digest,
        "pageDigest": page_digest,
        "functionBlocksDigest": fb_digest,
        "packageDigest": package_digest,
        "transportDigest": transport_digest,
        "status": "offline-definition-generated",
        "sourceSHA256": source_hashes,
    }
    (PKG_DIR / "source-checks.json").write_text(pretty_json(checks), encoding="utf-8")
    return checks


def main() -> None:
    definition_only = "--definition-only" in sys.argv[1:]
    ENT_DIR.mkdir(parents=True, exist_ok=True)
    PKG_DIR.mkdir(parents=True, exist_ok=True)

    # Clean stale entity files
    for p in ENT_DIR.glob("*.json"):
        p.unlink()

    entities = build_entities()
    for ent in sorted(entities, key=lambda x: x["name"]):
        (ENT_DIR / f"{ent['name']}.json").write_text(pretty_json(ent), encoding="utf-8")

    metadata = build_metadata(entities)
    (APP_DIR / "metadata.json").write_text(pretty_json(metadata), encoding="utf-8")

    blocks_index = {
        "schemaVersion": "magic.application-function-blocks/v1",
        "applicationKey": APP_KEY,
        "applicationUuid": APP_UUID,
        "modelRevision": MODEL_REVISION,
        "definitions": [{"key": k, "definition": p} for k, p in BLOCK_DEFS],
    }
    (BLK_DIR / "index.json").write_text(pretty_json(blocks_index), encoding="utf-8")

    assets_index = write_assets()
    pages_bundle = build_pages(entities)
    write_pages_multifile(PAGE_DIR, pages_bundle, compact=False)

    field_count = sum(len(e["fields"]) for e in entities)
    profile = {
        "schemaVersion": "clearledger.definition-profile/v1",
        "key": APP_KEY,
        "uuid": APP_UUID,
        "version": BUSINESS_VERSION,
        "modelRevision": MODEL_REVISION,
        "revisionOrigin": "local-definition-not-published",
        "purpose": "apparel-retail-wholesale-erp-core-phase1",
        "businessReady": False,
        "liveValidation": "not-run",
        "scope": "phase1-single-model-app-magicplatform-latest",
    }
    (DEF_DIR / "profile.json").write_text(pretty_json(profile), encoding="utf-8")

    readiness = {
        "schemaVersion": "clearledger.definition-readiness/v1",
        "version": BUSINESS_VERSION,
        "modelRevision": MODEL_REVISION,
        "businessReady": False,
        "liveReady": False,
        "entityCount": len(entities),
        "fieldCount": field_count,
        "pageCount": len(pages_bundle["pages"]),
        "dataSourceCount": len(pages_bundle["dataSources"]),
        "entityActionCount": len(metadata["authorization"]["entityActions"]),
        "appActionCount": len(metadata["authorization"]["appActions"]),
        "functionBlockCount": len(BLOCK_DEFS),
        "sourceReady": True,
        "liveValidation": "not-run",
        "limitations": [
            "offline validation, magicRunner@59cce0d3 import/build verification, and Go block simulation are not real PostgreSQL or Live magicPlatform acceptance",
            "aligned with magicRunner@59cce0d3 and magicBase@2e4ed44 MP-02..MP-08 contracts (budgetTier batch, fileRefs, inlineEdit, action serviceExpose, conditional checks, observation usage scene)",
            "single model app Phase 1 baseline; field-level cost isolation requires dual-app split or BFF",
        ],
    }
    (DEF_DIR / "readiness.json").write_text(pretty_json(readiness), encoding="utf-8")

    (DEF_DIR / "README.md").write_text(
        f"# ClearLedger 权威模型定义目录\n\n"
        f"- 应用标识：`{APP_KEY}`（UUID：`{APP_UUID}`，`pkgPrefix`：`{PKG_PREFIX}`）\n"
        f"- 版本：`{BUSINESS_VERSION}` / `modelRevision: {MODEL_REVISION}`\n"
        f"- 规模：{len(entities)} 实体 / {field_count} 字段 / {len(metadata['authorization']['entityActions'])} 实体动作 / {len(metadata['authorization']['appActions'])} 应用动作 / {len(BLOCK_DEFS)} Go 功能块 / {len(pages_bundle['pages'])} 页面 / {len(pages_bundle['dataSources'])} 数据源\n"
        f"- 页面布局：多文件目录 `application/pages/index.json`（`pages/`、`data-sources/`、`entity-views/`）\n"
        f"- 本目录由 `tools/generate_model.py` 确定性生成（`blocks/*/*.go` 与 `blocks/*/definition.json` 为手写生产源码）。\n",
        encoding="utf-8",
    )

    if definition_only:
        print(
            f"Generated ClearLedger definition only: "
            f"{len(entities)} entities, {field_count} fields, "
            f"{len(metadata['authorization']['entityActions'])} entityActions, "
            f"{len(metadata['authorization']['appActions'])} appActions, "
            f"{len(BLOCK_DEFS)} blocks, {len(pages_bundle['pages'])} pages, "
            f"{len(pages_bundle['dataSources'])} dataSources"
        )
        return

    checks = build_package(metadata, entities, pages_bundle, blocks_index, assets_index)

    (PKG_DIR / "README.md").write_text(
        f"# ClearLedger 候选模型包（Phase 1）\n\n"
        f"- 包文件：`package.zip`（{checks['transportDigest']}）\n"
        f"- `modelDigest`：`{checks['modelDigest']}`\n"
        f"- `pageDigest`：`{checks['pageDigest']}`\n"
        f"- `functionBlocksDigest`：`{checks['functionBlocksDigest']}`\n"
        f"- `packageDigest`：`{checks['packageDigest']}`\n"
        f"- 状态：离线生成；正式打包校验请使用 `tools/official_pack_and_verify.sh`（调用 `magicRunner` `modelpackage.Build`）。\n",
        encoding="utf-8",
    )

    print(
        f"Generated ClearLedger Phase 1 model package: "
        f"{checks['entityCount']} entities, {checks['fieldCount']} fields, "
        f"{checks['entityActionCount']} entityActions, {checks['appActionCount']} appActions, "
        f"{checks['functionBlockCount']} blocks, {checks['pageCount']} pages, "
        f"{checks['dataSourceCount']} dataSources"
    )


if __name__ == "__main__":
    main()
