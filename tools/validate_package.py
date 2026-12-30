#!/usr/bin/env python3
"""Independent strict offline validator for ClearLedger magicPlatform model package.

Validates entity rules, zero-value req safety, references, ScriptActionEffect
bindings, Go interpreter constraints, CAS SHA-256 role keys, page dataSources,
entityViews coverage, assets, checksums, and ZIP deterministic round-trip.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
import zipfile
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

VALID_SCALARS = {"string", "int64", "float64", "boolean", "datetime"}
VALID_CONSTRAINT_TOKENS = {"req", "max", "min", "range", "in", "re", "ro", "wo"}
ALLOWED_MUTATION_OPS = {"insert", "update", "adjust", "action"}
VALID_ENTRY_KINDS = {"", "main", "support", "embedded"}
VALID_CRUD_CAPS = {"query", "get", "create", "update", "delete"}
VALID_FILE_MIME_TYPES = {"image/jpeg", "image/png", "image/webp", "application/pdf"}
VALID_UNAUTHORIZED_BEHAVIORS = {"", "placeholder", "hide"}
MAX_FILE_REF_BYTES = 20 * 1024 * 1024
BUILTIN_PERM_BY_COMPONENT = {
    "instance-todos": "builtin-todos.read",
    "record-audit-log": "builtin-operation-logs.read",
    "instance-counters": "builtin-counters.read",
}

# Fields where numeric zero or empty is valid and MUST NOT carry req.
ZERO_ALLOWED_FIELDS = {
    "onHandGood", "reservedQty", "availableQty", "pendingShipQty",
    "purchaseInTransit", "transferInTransit", "returnPendingInspect",
    "defectiveQty", "borrowedInQty", "lentOutQty", "negativeDebtQty",
    "movingAvgCostCents", "ledgerSeq", "headerDiscountCents",
    "grossAmountCents", "settledCents", "totalAmountCents",
    "unallocatedCents", "amountCents", "arBalanceCents", "apBalanceCents",
    "internalOffsetCents", "refundDueCents", "refundPaidCents",
    "unitCostCents", "lineAmountCents", "lineSubtotalCents",
    "allocatedNetCents", "unitCostSnapshotCents", "lineRefundCents",
    "unitRefundCents", "listPriceCents", "dealPriceCents",
    "estFreightCents", "actualFreightCents", "deltaQty",
    "balanceBefore", "balanceAfter", "adjustmentDeltaCents",
    "shippedQty", "cancelledQty", "returnedQty", "receivedQty", "minPackQty",
}


def sha256_bytes(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def compact_json(obj: Any) -> bytes:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def fail(errors: list[str], msg: str) -> None:
    errors.append(msg)


def validate() -> list[str]:
    errors: list[str] = []

    meta = json.loads((APP_DIR / "metadata.json").read_text(encoding="utf-8"))
    pkg_prefix = meta.get("pkgPrefix", "")
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9]*", pkg_prefix):
        fail(errors, f"Invalid pkgPrefix: {pkg_prefix!r}")
    pkg_path = f"/{pkg_prefix}"

    # 1. Load & validate entities
    entities: dict[str, dict[str, Any]] = {}
    for p in sorted(ENT_DIR.glob("*.json")):
        ent = json.loads(p.read_text(encoding="utf-8"))
        name = ent["name"]
        if p.stem != name:
            fail(errors, f"Entity filename mismatch: {p.name} vs {name}")
        if ent["pkgPath"] != pkg_path:
            fail(errors, f"Entity {name} pkgPath mismatch: {ent['pkgPath']}")
        entities[name] = ent

    if len(entities) != 31:
        fail(errors, f"Expected 31 Phase 1 entities, got {len(entities)}")

    field_map_by_ent: dict[str, dict[str, dict[str, Any]]] = {}
    for name, ent in entities.items():
        fmap: dict[str, dict[str, Any]] = {}
        pks = []
        for f in ent["fields"]:
            fn = f["name"]
            if fn in fmap:
                fail(errors, f"{name}.{fn}: duplicate field")
            fmap[fn] = f
            spec = f["spec"]
            if spec["fieldName"] != fn:
                fail(errors, f"{name}.{fn}: spec.fieldName != name")
            if spec["primaryKey"]:
                pks.append(f)
            ftype = f["type"]
            tname = ftype["name"]
            is_ptr = bool(ftype["isPtr"])
            constraint = spec.get("constraint", "")
            tokens = [t for t in constraint.split(",") if t]
            tok_keys = [t.split("=")[0] for t in tokens]

            for tk in tok_keys:
                if tk not in VALID_CONSTRAINT_TOKENS:
                    fail(errors, f"{name}.{fn}: invalid constraint token {tk!r}")
            for tok in tokens:
                if tok.startswith("in="):
                    vals = tok[3:].split(":")
                    if not vals or any(v == "" or "," in v for v in vals) or len(vals) != len(set(vals)):
                        fail(errors, f"{name}.{fn}: invalid enum values in {tok!r}")

            if tname not in VALID_SCALARS:
                if ftype.get("pkgPath") != pkg_path or tname not in entities:
                    fail(errors, f"{name}.{fn}: unresolved relation target {ftype}")
            else:
                if is_ptr and "req" in tok_keys:
                    fail(errors, f"{name}.{fn}: nullable scalar MUST NOT have req")
                if tname == "boolean" and "req" in tok_keys:
                    fail(errors, f"{name}.{fn}: boolean field MUST NOT have req")
                if fn in ZERO_ALLOWED_FIELDS and "req" in tok_keys:
                    fail(errors, f"{name}.{fn}: zero-allowed field MUST NOT have req")

        if len(pks) != 1 or pks[0]["spec"]["valueDeclare"] != "snowflake" or pks[0]["type"]["name"] != "int64":
            fail(errors, f"{name}: must have exactly 1 int64 snowflake PK")
        field_map_by_ent[name] = fmap

        # Unique constraints reference valid fields
        for uq in ent.get("uniqueConstraints", []):
            for uf in uq["fields"]:
                if uf not in fmap:
                    fail(errors, f"{name}.unique {uq['name']}: missing field {uf}")

    # 2. Load & validate function blocks
    blocks_idx = json.loads((BLK_DIR / "index.json").read_text(encoding="utf-8"))
    if len(blocks_idx["definitions"]) != 12:
        fail(errors, f"Expected 12 function blocks, got {len(blocks_idx['definitions'])}")
    block_keys: set[str] = set()
    for entry in blocks_idx["definitions"]:
        bkey = entry["key"]
        block_keys.add(bkey)
        bdef_path = BLK_DIR / entry["definition"]
        if not bdef_path.exists():
            fail(errors, f"Block definition missing: {bdef_path}")
            continue
        bdef = json.loads(bdef_path.read_text(encoding="utf-8"))
        if bdef["key"] != bkey:
            fail(errors, f"Block key mismatch: {bdef['key']} vs {bkey}")
        for sf in bdef["sourceFiles"]:
            sf_path = BLK_DIR / sf
            if not sf_path.exists():
                fail(errors, f"Block source missing: {sf_path}")
                continue
            src = sf_path.read_text(encoding="utf-8")
            if not re.search(r"^\s*package\s+block\b", src, re.M):
                fail(errors, f"{sf}: must declare package block")
            if re.search(r"\bfunc\s+init\s*\(", src):
                fail(errors, f"{sf}: MUST NOT define func init()")
            if re.search(r"\bgo\s+[A-Za-z_]", src):
                fail(errors, f"{sf}: MUST NOT spawn goroutines")
            if re.search(r'"operation"\s*:\s*"delete"', src):
                fail(errors, f"{sf}: ScriptActionEffect MUST NOT emit delete mutation")
            if sf.endswith("main.go") and "func Handle(ctx context.Context, input map[string]any, output map[string]any) error" not in src:
                fail(errors, f"{sf}: missing standard Handle entrypoint signature")
            # Import whitelist
            for imp_block in re.findall(r"import\s*\((.*?)\)", src, re.S):
                for imp in re.findall(r'"([^"]+)"', imp_block):
                    if imp not in {
                        "context", "encoding/json", "fmt", "strconv", "strings",
                        "github.com/muidea/magicBase/internal/modules/blocks/interpreter/pkg/helper",
                    }:
                        fail(errors, f"{sf}: unexpected import {imp!r}")

    # Precompute server-injected / system-managed fields, form-reserved fields, and declared action keys per entity
    server_injected: dict[str, set[str]] = {}
    protected_fields: dict[str, set[str]] = {}
    form_reserved: dict[str, set[str]] = {}
    declared_action_keys: dict[str, set[str]] = {}
    for name, ent in entities.items():
        inj: set[str] = set()
        prot: set[str] = set()
        fres: set[str] = {"namespace"}
        for f in ent["fields"]:
            if f["spec"].get("primaryKey"):
                fres.add(f["name"])
        for blk in ent.get("blockInfo", []):
            if blk.get("key") == "codeGenerator":
                bf = ((blk.get("stageInfo") or {}).get("functions") or {}).get("insert", {}).get("bindField")
                if bf:
                    inj.add(bf)
                    prot.add(bf)
                    fres.add(bf)
        wr_e = ent.get("writeRules") or {}
        if wr_e.get("versionField"):
            prot.add(wr_e["versionField"])
            fres.add(wr_e["versionField"])
        for af in (wr_e.get("audit") or {}).values():
            prot.add(af)
            fres.add(af)
        for comp in wr_e.get("computed", []):
            if comp.get("targetField"):
                inj.add(comp["targetField"])
                prot.add(comp["targetField"])
                fres.add(comp["targetField"])
        state_e = wr_e.get("state") or {}
        if state_e.get("field"):
            prot.add(state_e["field"])
            if not state_e.get("editableTransitions"):
                fres.add(state_e["field"])
        act_keys: set[str] = set()
        for a in wr_e.get("actions", []):
            act_keys.add(a["key"])
            for mk in ("timeField", "subjectField"):
                if a.get(mk):
                    prot.add(a[mk])
                    fres.add(a[mk])
            for inf in a.get("inputFields", []):
                fres.add(inf)
        server_injected[name] = inj
        protected_fields[name] = prot
        form_reserved[name] = fres
        declared_action_keys[name] = act_keys

    # 3. Validate writeRules & ScriptActionEffect bindings
    declared_eas: set[tuple[str, str]] = set()
    for name, ent in entities.items():
        wr = ent.get("writeRules", {})
        fmap = field_map_by_ent[name]
        if wr.get("apiVersion") != "magic.entity-write-rules/v1":
            fail(errors, f"{name}: invalid writeRules.apiVersion")
        if wr.get("versionField") not in fmap:
            fail(errors, f"{name}: missing versionField")
        for af in (wr.get("audit") or {}).values():
            if af not in fmap:
                fail(errors, f"{name}: audit field {af} missing")
            elif not fmap[af]["type"]["isPtr"]:
                fail(errors, f"{name}: audit field {af} should be nullable (isPtr)")
        for cf in wr.get("calendarDates", []):
            if cf not in fmap or fmap[cf]["type"]["name"] != "string":
                fail(errors, f"{name}: calendarDate field {cf} must be string")
        for comp in wr.get("computed", []):
            for k in ("targetField", "leftField", "rightField"):
                if comp.get(k) not in fmap:
                    fail(errors, f"{name}: computed references missing field {comp.get(k)}")

        for ref in wr.get("references", []):
            rf = ref.get("field")
            tf = ref.get("targetField")
            allowed = ref.get("allowed")
            if rf not in fmap or fmap[rf]["type"]["name"] not in entities:
                fail(errors, f"{name}.references: field {rf!r} is not a relation on {name}")
                continue
            target_ent = fmap[rf]["type"]["name"]
            if tf not in field_map_by_ent[target_ent]:
                fail(errors, f"{name}.references: targetField {target_ent}.{tf} missing")
            if not allowed or not isinstance(allowed, list):
                fail(errors, f"{name}.references: allowed must be non-empty list for {rf}")

        for asn in wr.get("assertions", []):
            left = asn.get("left") or []
            right = asn.get("right") or []
            if len(left) != 2 or len(right) != 1:
                fail(errors, f"{name}.assertions.{asn.get('key')}: invalid left/right shape")
                continue
            fk, tf = left
            lf = right[0]
            if fk not in fmap or fmap[fk]["type"]["name"] not in entities:
                fail(errors, f"{name}.assertions.{asn.get('key')}: left[0]={fk!r} is not a relation")
                continue
            target_ent = fmap[fk]["type"]["name"]
            if tf not in field_map_by_ent[target_ent]:
                fail(errors, f"{name}.assertions.{asn.get('key')}: missing {target_ent}.{tf}")
            if lf not in fmap:
                fail(errors, f"{name}.assertions.{asn.get('key')}: missing local field {name}.{lf}")
            when = asn.get("when")
            if when and when.get("field") not in fmap:
                fail(errors, f"{name}.assertions.{asn.get('key')}: missing when.field {when.get('field')}")

        for imf in wr.get("immutable", []):
            if imf not in fmap:
                fail(errors, f"{name}.immutable: missing field {imf!r}")
            else:
                ft = fmap[imf]["type"]
                tname = ft["name"]
                is_ptr = bool(ft["isPtr"])
                ok_string = tname == "string" and not is_ptr
                ok_rel = tname in entities and is_ptr
                if not (ok_string or ok_rel):
                    fail(errors, f"{name}.immutable: field {imf!r} ({tname}, isPtr={is_ptr}) must be non-pointer string or pointer relation")

        for group in wr.get("anyNonNull", []):
            if not isinstance(group, list) or len(group) < 2:
                fail(errors, f"{name}.anyNonNull: group must list >= 2 fields")
                continue
            for gf in group:
                if gf not in fmap:
                    fail(errors, f"{name}.anyNonNull: field {gf!r} missing")
                else:
                    ft = fmap[gf]["type"]
                    if not (ft["isPtr"] and ft["name"] in {"float32", "float64"}):
                        fail(errors, f"{name}.anyNonNull: field {gf!r} must be nullable float32/float64")

        valid_check_ops = {"lt", "lte", "eqAdd", "eqSub", "matches", "notNull", "null", "nonBlank"}
        for chk in wr.get("checks", []):
            op = chk.get("operator")
            cf = chk.get("field")
            if op not in valid_check_ops:
                fail(errors, f"{name}.checks.{chk.get('key')}: invalid operator {op!r}")
            if cf not in fmap:
                fail(errors, f"{name}.checks.{chk.get('key')}: missing field {cf!r}")
            if op in {"lt", "lte"} and chk.get("otherField") not in fmap:
                fail(errors, f"{name}.checks.{chk.get('key')}: missing otherField {chk.get('otherField')!r}")
            if op in {"eqAdd", "eqSub"}:
                for rk in ("otherField", "rightField"):
                    if chk.get(rk) not in fmap:
                        fail(errors, f"{name}.checks.{chk.get('key')}: missing {rk} {chk.get(rk)!r}")
            if op == "matches":
                pat = chk.get("pattern", "")
                try:
                    re.compile(pat)
                except re.error as exc:
                    fail(errors, f"{name}.checks.{chk.get('key')}: invalid regex {pat!r}: {exc}")
            when = chk.get("when")
            if when and when.get("field") not in fmap:
                fail(errors, f"{name}.checks.{chk.get('key')}: missing when.field {when.get('field')!r}")

        for fr in wr.get("fileRefs", []):
            ff = fr.get("field")
            if ff not in fmap:
                fail(errors, f"{name}.fileRefs: missing field {ff!r}")
            else:
                fobj = fmap[ff]
                if fobj["type"]["name"] != "string" or fobj["type"]["name"] in entities:
                    fail(errors, f"{name}.fileRefs.{ff}: must be scalar string field")
                if "detail" not in fobj["spec"].get("viewDeclare", []):
                    fail(errors, f"{name}.fileRefs.{ff}: must include detail viewDeclare")
                ftoks = [t.split("=")[0] for t in fobj["spec"].get("constraint", "").split(",") if t]
                if "ro" in ftoks or "wo" in ftoks:
                    fail(errors, f"{name}.fileRefs.{ff}: must be writable (no ro/wo)")
            mb = fr.get("maxBytes", 0)
            if not isinstance(mb, int) or mb <= 0 or mb > MAX_FILE_REF_BYTES:
                fail(errors, f"{name}.fileRefs.{ff}: maxBytes {mb!r} out of range (1..{MAX_FILE_REF_BYTES})")
            cts = fr.get("allowedContentTypes") or []
            if not cts or any(ct not in VALID_FILE_MIME_TYPES for ct in cts):
                fail(errors, f"{name}.fileRefs.{ff}: invalid allowedContentTypes {cts!r}")

        state_cfg = wr.get("state")
        valid_states = set()
        if state_cfg:
            sf = state_cfg["field"]
            if sf not in fmap:
                fail(errors, f"{name}: state field {sf} missing")
            else:
                for tok in fmap[sf]["spec"]["constraint"].split(","):
                    if tok.startswith("in="):
                        valid_states = set(tok[3:].split(":"))
            if state_cfg["initial"] not in valid_states:
                fail(errors, f"{name}: initial state {state_cfg['initial']} not in enum {valid_states}")
            for tr in state_cfg.get("transitions", []):
                if tr.get("from") == tr.get("to"):
                    fail(errors, f"{name}.state.transitions: forbidden self-transition {tr.get('from')!r} -> {tr.get('to')!r}")

        for act in wr.get("actions", []):
            akey = act["key"]
            declared_eas.add((f"{pkg_path}/{name}", akey))
            to_state = act.get("to")
            if to_state not in ("", None):
                if valid_states and to_state not in valid_states:
                    fail(errors, f"{name}.{akey}: to state {to_state} not in {valid_states}")
                if act.get("from") == to_state:
                    fail(errors, f"{name}.{akey}: forbidden self-transition {act.get('from')!r} -> {to_state!r}")
                for fs in act.get("fromStates", []):
                    if fs == to_state:
                        fail(errors, f"{name}.{akey}: forbidden self-transition {fs!r} -> {to_state!r}")
            eff = act.get("scriptEffect")
            if to_state in ("", None):
                if not eff:
                    fail(errors, f"{name}.{akey}: direct script action (to='') must declare scriptEffect")
                for forbidden_k in ("inputFields", "nonBlankInputs", "subjectField", "timeField"):
                    if act.get(forbidden_k):
                        fail(errors, f"{name}.{akey}: direct script action forbids {forbidden_k!r}")
            if eff:
                btier = eff.get("budgetTier", "")
                if btier not in {"", "default", "batch"}:
                    fail(errors, f"{name}.{akey}: invalid budgetTier {btier!r}")
                cap_t, cap_q, cap_p, cap_m = (3000, 32, 200, 200) if btier == "batch" else (1000, 16, 100, 64)
                if eff.get("timeoutMs", 0) > cap_t:
                    fail(errors, f"{name}.{akey}: timeoutMs exceeds {btier or 'default'} cap {cap_t}")
                if eff.get("maxReadQueries", 0) > cap_q:
                    fail(errors, f"{name}.{akey}: maxReadQueries exceeds {btier or 'default'} cap {cap_q}")
                if eff.get("maxReadPageSize", 0) > cap_p:
                    fail(errors, f"{name}.{akey}: maxReadPageSize exceeds {btier or 'default'} cap {cap_p}")
                if eff.get("maxMutations", 0) > cap_m:
                    fail(errors, f"{name}.{akey}: maxMutations exceeds {btier or 'default'} cap {cap_m}")
                if eff["scriptKey"] not in block_keys:
                    fail(errors, f"{name}.{akey}: unknown scriptKey {eff['scriptKey']}")
                for rent in eff.get("allowedReadEntities", []):
                    rn = rent.split("/")[-1]
                    if rn not in entities:
                        fail(errors, f"{name}.{akey}: unknown allowedReadEntity {rent}")
                for wt in eff.get("writeTargets", []):
                    wn = wt["entity"].split("/")[-1]
                    if wn not in entities:
                        fail(errors, f"{name}.{akey}: unknown writeTarget {wt['entity']}")
                        continue
                    ops = wt.get("operations", [])
                    for op in ops:
                        if op not in ALLOWED_MUTATION_OPS:
                            fail(errors, f"{name}.{akey}: forbidden mutation op {op!r} on {wn}")
                    if "action" in ops:
                        wt_acts = wt.get("actions") or []
                        if not wt_acts:
                            fail(errors, f"{name}.{akey}: writeTarget {wn} operation 'action' requires non-empty actions list")
                        for wact in wt_acts:
                            if wact not in declared_action_keys[wn]:
                                fail(errors, f"{name}.{akey}: writeTarget {wn} references undeclared action {wact!r}")
                    for wf in wt.get("fields", []):
                        if wf not in field_map_by_ent[wn]:
                            fail(errors, f"{name}.{akey}: unknown writeTarget field {wn}.{wf}")
                        elif wf in protected_fields[wn]:
                            fail(errors, f"{name}.{akey}: writeTarget field {wn}.{wf} is system/state-managed and forbidden")

        # MP-05 serviceExpose action:* coverage
        se_caps = {c["key"]: bool(c.get("enabled")) for c in (ent.get("serviceExpose") or {}).get("capabilities", [])}
        for akey in declared_action_keys[name]:
            if not se_caps.get(f"action:{akey}"):
                fail(errors, f"{name}.serviceExpose: missing enabled action:{akey}")
        for cap_k in se_caps:
            if cap_k.startswith("action:"):
                ak = cap_k.split(":", 1)[1]
                if ak not in declared_action_keys[name]:
                    fail(errors, f"{name}.serviceExpose: undeclared action capability {cap_k!r}")
            elif cap_k not in VALID_CRUD_CAPS:
                fail(errors, f"{name}.serviceExpose: unknown capability {cap_k!r}")

    # 4. Validate metadata CAS authorization & SHA-256 role keys
    auth = meta["authorization"]
    meta_eas = {(x["entity"], x["action"]) for x in auth.get("entityActions", [])}
    if meta_eas != declared_eas:
        fail(errors, f"metadata entityActions mismatch: missing={declared_eas - meta_eas}, extra={meta_eas - declared_eas}")

    meta_aas = {x["action"] for x in auth.get("appActions", [])}
    expected_ea_roles = {
        "entity-action-" + hashlib.sha256(f"/apps/entity-actions{e}/{a}".encode()).hexdigest()
        for e, a in meta_eas
    }
    expected_aa_roles = {
        "app-action-" + hashlib.sha256(f"/apps/app-actions/{a}".encode()).hexdigest()
        for a in meta_aas
    }
    valid_static_roles = {
        "application-viewer", "application-editor", "application-manager",
        "application-data-read", "application-data-write", "application-data-delete",
        "application-operation-logs-reader", "application-counters-reader", "application-todos-reader",
    }
    for tmpl in auth.get("templates", []):
        if tmpl.get("key") == "observation-ops" and tmpl.get("scene") != "usage":
            fail(errors, f"Template observation-ops must use scene='usage', got {tmpl.get('scene')!r}")
        for rk in tmpl.get("roleKeys", []):
            if rk.startswith("entity-action-"):
                if rk not in expected_ea_roles:
                    fail(errors, f"Template {tmpl['key']} unknown entity action role {rk}")
                if tmpl.get("subjectType") == "endpoint":
                    fail(errors, f"Endpoint template {tmpl['key']} MUST NOT hold entity action role")
            elif rk.startswith("app-action-"):
                if rk not in expected_aa_roles:
                    fail(errors, f"Template {tmpl['key']} unknown app action role {rk}")
                if tmpl.get("subjectType") == "endpoint":
                    fail(errors, f"Endpoint template {tmpl['key']} MUST NOT hold app action role")
            elif rk not in valid_static_roles:
                fail(errors, f"Template {tmpl['key']} unknown role {rk}")

    for aa in meta.get("actions", []):
        eff = aa.get("scriptEffect", {})
        btier = eff.get("budgetTier", "")
        if btier not in {"", "default", "batch"}:
            fail(errors, f"AppAction {aa['key']}: invalid budgetTier {btier!r}")
        cap_t, cap_q, cap_p, cap_m = (3000, 32, 200, 200) if btier == "batch" else (1000, 16, 100, 64)
        if eff.get("timeoutMs", 0) > cap_t or eff.get("maxReadQueries", 0) > cap_q or eff.get("maxReadPageSize", 0) > cap_p or eff.get("maxMutations", 0) > cap_m:
            fail(errors, f"AppAction {aa['key']}: scriptEffect budget exceeds {btier or 'default'} cap")
        if eff.get("scriptKey") not in block_keys:
            fail(errors, f"AppAction {aa['key']}: unknown scriptKey {eff.get('scriptKey')}")
        if eff.get("writeTargets"):
            fail(errors, f"AppAction {aa['key']}: expected read-only empty writeTargets")

    # 5. Validate multi-file pages definition
    if (PAGE_DIR / "definition.json").exists():
        fail(errors, "Legacy single-file definition/application/pages/definition.json must be removed")
    if (UNPACKED_DIR / "application" / "pages" / "definition.json").exists():
        fail(errors, "Legacy single-file package/unpacked/application/pages/definition.json must be removed")

    pages_index = json.loads((PAGE_DIR / "index.json").read_text(encoding="utf-8"))
    if pages_index.get("schemaVersion") != "magic.application-ui/v1":
        fail(errors, "Invalid pages schemaVersion")
    if pages_index.get("timezone") != "Asia/Shanghai":
        fail(errors, f"Expected pages.timezone='Asia/Shanghai', got {pages_index.get('timezone')!r}")

    pages_list: list[dict[str, Any]] = []
    for pe in pages_index.get("pages", []):
        pp = PAGE_DIR / pe["path"]
        if not pp.exists():
            fail(errors, f"Page file missing: {pe['path']}")
            continue
        pages_list.append(json.loads(pp.read_text(encoding="utf-8")))

    ds_list: list[dict[str, Any]] = []
    for de in pages_index.get("dataSources", []):
        dp = PAGE_DIR / de["path"]
        if not dp.exists():
            fail(errors, f"DataSource file missing: {de['path']}")
            continue
        ds_list.append(json.loads(dp.read_text(encoding="utf-8")))

    ev_entries: dict[str, dict[str, Any]] = {}
    for ee in pages_index.get("entityViews", []):
        ep = PAGE_DIR / ee["path"]
        if not ep.exists():
            fail(errors, f"EntityView file missing: {ee['path']}")
            continue
        ev_entries[ee["entity"]] = json.loads(ep.read_text(encoding="utf-8"))

    page_keys = {p["key"] for p in pages_list}
    if pages_index.get("navigationMode") not in ("top", "tree"):
        fail(errors, f"Invalid navigationMode: {pages_index.get('navigationMode')!r}")
    nav_seen: set[str] = set()

    def walk_nav(items: list[Any], depth: int = 0) -> None:
        if depth > 8:
            fail(errors, "Navigation nesting depth > 8")
            return
        for item in items:
            if isinstance(item, str):
                if item not in page_keys:
                    fail(errors, f"Navigation references missing page {item}")
                elif item in nav_seen:
                    fail(errors, f"Duplicate navigation entry {item}")
                else:
                    nav_seen.add(item)
            elif isinstance(item, dict) and isinstance(item.get("group"), str) and item["group"].strip():
                children = item.get("children")
                if not isinstance(children, list) or not children:
                    fail(errors, f"Navigation group {item.get('group')!r} has empty children")
                else:
                    walk_nav(children, depth + 1)
            else:
                fail(errors, f"Invalid navigation item: {item!r}")

    walk_nav(pages_index.get("navigation") or [])
    expected_nav_pages = {p["key"] for p in pages_list if p.get("navigation")}
    if nav_seen != expected_nav_pages:
        fail(errors, f"Navigation entries mismatch page.navigation=true: nav={sorted(nav_seen)}, pages={sorted(expected_nav_pages)}")

    ds_map = {ds["key"]: ds for ds in ds_list}
    for ds in ds_list:
        if "maxGroups" in ds:
            fail(errors, f"DataSource {ds['key']}: forbidden non-standard field 'maxGroups'")
        en = ds["entity"].split("/")[-1]
        if en not in entities:
            fail(errors, f"DataSource {ds['key']}: unknown entity {en}")
            continue
        fmap = field_map_by_ent[en]
        for fld in ds.get("fields", []):
            if fld not in fmap:
                fail(errors, f"DataSource {ds['key']}: missing field {en}.{fld}")
        if ds["mode"] in ("list", "options"):
            ob = ds.get("orderBy", [])
            if not ob or ob[-1]["field"] != "id":
                fail(errors, f"DataSource {ds['key']}: orderBy must end with id")
            if ds["pagination"]["maxPageSize"] > 100:
                fail(errors, f"DataSource {ds['key']}: maxPageSize > 100")
        if len(ds.get("filters", [])) > 12:
            fail(errors, f"DataSource {ds['key']}: filters > 12")
        if len(ds.get("groupBy", [])) > 4:
            fail(errors, f"DataSource {ds['key']}: groupBy > 4")

    covered_entities: set[str] = set()
    wired_actions: set[tuple[str, str]] = set()
    forms_by_ent: dict[str, list[tuple[str, str]]] = {}
    inline_create_ents: set[str] = set()
    inline_update_ents: set[str] = set()
    selected_detail_actions: dict[str, set[str]] = {}
    used_ds: set[str] = set()
    mounted_builtin_perms: set[str] = set()
    for pg in pages_list:
        for ta in pg.get("toolbarActions", []):
            if ta not in meta_aas:
                fail(errors, f"Page {pg['key']}: unknown toolbarAction {ta}")
        parent_ds_fields: set[str] = set()
        for c0 in pg.get("components", []):
            for dsk in c0.get("dataSources", []):
                ds0 = ds_map.get(dsk)
                if ds0 and ds0.get("mode") == "detail":
                    parent_ds_fields.update(ds0.get("fields", []))
        for comp in pg.get("components", []):
            ctype = comp.get("type")
            if ctype in BUILTIN_PERM_BY_COMPONENT:
                mounted_builtin_perms.add(BUILTIN_PERM_BY_COMPONENT[ctype])
            for dsk in comp.get("dataSources", []):
                if dsk not in ds_map:
                    fail(errors, f"Page {pg['key']}.{comp['key']}: unknown dataSource {dsk}")
                else:
                    used_ds.add(dsk)
            props = comp.get("properties", {})
            for lb in (props.get("linkBindings") or {}).values():
                if isinstance(lb, dict) and lb.get("source"):
                    if lb["source"] not in ds_map:
                        fail(errors, f"Page {pg['key']}.{comp['key']}: linkBinding source {lb['source']!r} missing")
                    else:
                        used_ds.add(lb["source"])
            ub = props.get("unauthorizedBehavior", "")
            if ub not in VALID_UNAUTHORIZED_BEHAVIORS:
                fail(errors, f"Page {pg['key']}.{comp['key']}: invalid unauthorizedBehavior {ub!r}")
            if ctype == "time-series-chart" and (comp.get("presentation") or {}).get("fields"):
                fail(errors, f"Page {pg['key']}.{comp['key']}: time-series-chart forbids presentation.fields")
            if ctype == "entity-table" and comp.get("dataSources"):
                ds_obj = ds_map.get(comp["dataSources"][0])
                if ds_obj:
                    want_filters = [f["field"] for f in ds_obj.get("filters", [])]
                    got_filters = props.get("filters", [])
                    if got_filters != want_filters:
                        fail(errors, f"Page {pg['key']}.{comp['key']}: filters {got_filters} != dataSource {ds_obj['key']} filters {want_filters}")
                if props.get("selectionFrom") and (props.get("actions") or props.get("readonly") is False):
                    first_ds = comp["dataSources"][0]
                    paired = any(
                        other.get("type") == "grouped-board" and first_ds in (other.get("dataSources") or [])
                        for other in pg.get("components", [])
                    )
                    if not paired:
                        fail(errors, f"Page {pg['key']}.{comp['key']}: selectionFrom with actions or non-readonly requires a paired grouped-board sharing {first_ds}")
            ent_path = props.get("entity")
            ent_name = ent_path.split("/")[-1] if ent_path else None
            if ent_path:
                covered_entities.add(ent_path)
            if ctype == "distribution-chart":
                if not props.get("groupBy") or not props.get("value"):
                    fail(errors, f"Page {pg['key']}.{comp['key']}: distribution-chart requires groupBy and value")
                for bad in ("dimensionField", "metric"):
                    if bad in props:
                        fail(errors, f"Page {pg['key']}.{comp['key']}: distribution-chart forbids {bad!r}")
            if ctype == "grouped-board":
                for bad in ("createPage", "detailPage", "editorPage"):
                    if bad in props:
                        fail(errors, f"Page {pg['key']}.{comp['key']}: grouped-board forbids {bad!r}")
            if ctype == "entity-form":
                if not ent_name or ent_name not in entities:
                    fail(errors, f"Page {pg['key']}.{comp['key']}: invalid entity-form entity {ent_path!r}")
                else:
                    forms_by_ent.setdefault(ent_name, []).append((props.get("mode", ""), props.get("recordSource", "")))
                    fmap = field_map_by_ent[ent_name]
                    for sec in props.get("sections", []):
                        for fld in sec.get("fields", []):
                            if fld not in fmap:
                                fail(errors, f"Page {pg['key']}.{comp['key']}: missing form field {ent_name}.{fld}")
                                continue
                            if fld in server_injected[ent_name]:
                                fail(errors, f"Page {pg['key']}.{comp['key']}: server-injected field {ent_name}.{fld} must not be editable in form")
                            if fld in form_reserved[ent_name]:
                                fail(errors, f"Page {pg['key']}.{comp['key']}: reserved/action-controlled field {ent_name}.{fld} must not be editable in frozen form")
                            f_spec = fmap[fld]["spec"]
                            if "detail" not in f_spec.get("viewDeclare", []):
                                fail(errors, f"Page {pg['key']}.{comp['key']}: form field {ent_name}.{fld} missing detail viewDeclare")
                            ftoks = [t.split("=")[0] for t in f_spec.get("constraint", "").split(",") if t]
                            if "ro" in ftoks or "wo" in ftoks:
                                fail(errors, f"Page {pg['key']}.{comp['key']}: ro/wo field {ent_name}.{fld} must not be editable in frozen form")
                    for pf in props.get("createPrefill", []):
                        if pf not in fmap:
                            fail(errors, f"Page {pg['key']}.{comp['key']}: createPrefill field {ent_name}.{pf} missing")
                            continue
                        if pf in form_reserved[ent_name]:
                            fail(errors, f"Page {pg['key']}.{comp['key']}: createPrefill reserved/action-controlled field {ent_name}.{pf} forbidden")
                        f_spec = fmap[pf]["spec"]
                        if "detail" not in f_spec.get("viewDeclare", []):
                            fail(errors, f"Page {pg['key']}.{comp['key']}: createPrefill field {ent_name}.{pf} missing detail viewDeclare")
                        ftoks = [t.split("=")[0] for t in f_spec.get("constraint", "").split(",") if t]
                        if "ro" in ftoks or "wo" in ftoks:
                            fail(errors, f"Page {pg['key']}.{comp['key']}: createPrefill ro/wo field {ent_name}.{pf} forbidden")
                    rs = props.get("recordSource")
                    if rs:
                        if rs not in ds_map:
                            fail(errors, f"Page {pg['key']}.{comp['key']}: recordSource {rs!r} missing")
                        else:
                            used_ds.add(rs)
            if ctype == "selected-entity-detail" and ent_name:
                for ak in props.get("actions", []):
                    if ak.startswith(f"{ent_name}."):
                        selected_detail_actions.setdefault(ent_name, set()).add(ak.split(".", 1)[1])
            if ctype == "related-records":
                if not ent_name or ent_name not in entities:
                    fail(errors, f"Page {pg['key']}.{comp['key']}: invalid related-records entity {ent_path!r}")
                else:
                    rel_f = props.get("relationField")
                    if rel_f not in field_map_by_ent[ent_name]:
                        fail(errors, f"Page {pg['key']}.{comp['key']}: missing relationField {ent_name}.{rel_f}")
                    for pf in props.get("createPrefill", []):
                        if not all(k in pf for k in ("field", "from", "path")):
                            fail(errors, f"Page {pg['key']}.{comp['key']}: related-records createPrefill item missing field/from/path")
                    ie = props.get("inlineEdit")
                    if ie and ie.get("enabled"):
                        if ie.get("allowCreate"):
                            inline_create_ents.add(ent_name)
                        if ie.get("allowUpdate"):
                            inline_update_ents.add(ent_name)
                        ie_fields = ie.get("fields") or []
                        if not (1 <= len(ie_fields) <= 24):
                            fail(errors, f"Page {pg['key']}.{comp['key']}: inlineEdit.fields must contain 1..24 fields")
                        if not (ie.get("allowCreate") or ie.get("allowUpdate") or ie.get("allowDelete")):
                            fail(errors, f"Page {pg['key']}.{comp['key']}: inlineEdit must enable at least one of allowCreate/allowUpdate/allowDelete")
                        ev_obj = ev_entries.get(ent_path) or {}
                        ev_field_names = {f["name"] for f in ev_obj.get("fields", [])}
                        ds_field_names: set[str] = set()
                        for dsk in comp.get("dataSources", []):
                            ds_field_names.update((ds_map.get(dsk) or {}).get("fields", []))
                        for ief in ie_fields:
                            if ief in {"id", "namespace", rel_f}:
                                fail(errors, f"Page {pg['key']}.{comp['key']}: inlineEdit forbids {ief!r}")
                            if ief not in ev_field_names or ief not in ds_field_names:
                                fail(errors, f"Page {pg['key']}.{comp['key']}: inlineEdit field {ief!r} must exist in entityView and bound R-* dataSource")
                        if ie.get("editableParentStates"):
                            psf = ie.get("parentStateField", "")
                            if not psf or psf not in parent_ds_fields:
                                fail(errors, f"Page {pg['key']}.{comp['key']}: inlineEdit parentStateField {psf!r} must be projected on parent D-* dataSource")
            for ak in props.get("actions", []):
                if "." in ak:
                    en, a = ak.split(".", 1)
                    if ctype == "selected-entity-detail" and a in {"create", "update", "delete"}:
                        ent_obj = entities.get(en)
                        caps = {c["key"]: c["enabled"] for c in ent_obj["serviceExpose"]["capabilities"]} if ent_obj else {}
                        if not ent_obj or not caps.get(a) or a not in (pages_index.get("actions") or {}).get(en, []):
                            fail(errors, f"Page {pg['key']}.{comp['key']}: CRUD action {ak} not enabled in serviceExpose/pages.actions")
                    elif (f"{pkg_path}/{en}", a) not in declared_eas:
                        fail(errors, f"Page {pg['key']}.{comp['key']}: unknown action {ak}")
                    else:
                        wired_actions.add((f"{pkg_path}/{en}", a))
            for link_k in ("detailPage", "createPage", "editorPage"):
                if props.get(link_k) and props[link_k] not in page_keys:
                    fail(errors, f"Page {pg['key']}.{comp['key']}: {link_k}={props[link_k]} missing")

    declared_perms = {p["key"] for p in auth.get("permissions", [])}
    if declared_perms != mounted_builtin_perms:
        fail(errors, f"authorization.permissions mismatch vs mounted builtin blocks: declared={sorted(declared_perms)}, mounted={sorted(mounted_builtin_perms)}")

    expected_ev = {f"{pkg_path}/{n}" for n in entities}
    actual_ev = set(ev_entries.keys())
    if actual_ev != expected_ev:
        fail(errors, f"entityViews mismatch: missing={expected_ev - actual_ev}, extra={actual_ev - expected_ev}")
    for ek, ev in sorted(ev_entries.items()):
        ename = ek.split("/")[-1]
        for cap_k in (ev.get("capabilities") or {}):
            if cap_k not in VALID_CRUD_CAPS:
                fail(errors, f"entityView {ek}: capabilities must be CRUD-only, found {cap_k!r}")
        kind = (ev.get("entry") or {}).get("kind", "")
        if kind not in VALID_ENTRY_KINDS:
            fail(errors, f"entityView {ek}: invalid entry.kind {kind!r} (allowed: {sorted(VALID_ENTRY_KINDS)})")
        fmap = field_map_by_ent.get(ename, {})
        rel_fields = {r["field"] for r in ev.get("relations", [])}
        for evf in ev.get("fields", []):
            fn = evf["name"]
            if evf.get("type") == "datetime":
                fail(errors, f"entityView {ek}.{fn}: forbidden type 'datetime' (must be string/date-time)")
            ef = fmap.get(fn)
            if not ef:
                continue
            ft = ef["type"]["name"]
            if ft == "datetime":
                if evf.get("type") != "string" or evf.get("format") != "date-time" or evf.get("widget") != "datetime":
                    fail(errors, f"entityView {ek}.{fn}: datetime field must map to type=string, format=date-time, widget=datetime")
            if ft in entities:
                if fn not in rel_fields:
                    fail(errors, f"entityView {ek}.{fn}: relation field missing from entityView.relations")
                if evf.get("sortable") is not False:
                    fail(errors, f"entityView {ek}.{fn}: relation field must have sortable=false")
            tok_keys = [t.split("=")[0] for t in ef["spec"].get("constraint", "").split(",") if t]
            expected_req = "req" in tok_keys
            if bool(evf.get("required")) != expected_req:
                fail(errors, f"entityView {ek}.{fn}: required={evf.get('required')} != constraint req={expected_req}")

    for ename, acts in sorted((pages_index.get("actions") or {}).items()):
        fs = forms_by_ent.get(ename, [])
        sel_acts = selected_detail_actions.get(ename, set())
        for a in acts:
            if a == "create":
                ok_create = any(m != "update" for m, _ in fs) or "create" in sel_acts
                if not ok_create:
                    fail(errors, f"pages.actions {ename}.create: missing matching entity-form or selected-entity-detail consumer")
            if a == "update":
                ok_update = any(m != "create" and bool(rs) for m, rs in fs) or "update" in sel_acts
                if not ok_update:
                    fail(errors, f"pages.actions {ename}.update: missing matching entity-form or selected-entity-detail update consumer")

    for ename, ent in sorted(entities.items()):
        fs = forms_by_ent.get(ename, [])
        sel_acts = selected_detail_actions.get(ename, set())
        caps = {c["key"]: c["enabled"] for c in ent["serviceExpose"]["capabilities"]}
        if caps.get("create"):
            ok_create = (
                any(m != "update" for m, _ in fs)
                or "create" in sel_acts
                or ename in inline_create_ents
            )
            if not ok_create:
                fail(errors, f"Entity {ename}: serviceExpose create=true has no UI create consumer (entity-form, selected-entity-detail, or inlineEdit)")
        if caps.get("update"):
            ok_update = (
                any(m != "create" and bool(rs) for m, rs in fs)
                or "update" in sel_acts
                or ename in inline_update_ents
            )
            if not ok_update:
                fail(errors, f"Entity {ename}: serviceExpose update=true has no UI update consumer (entity-form, selected-entity-detail, or inlineEdit)")

    unused_ds = sorted(set(ds_map) - used_ds)
    if unused_ds:
        fail(errors, f"Unused dataSources detected: {unused_ds}")

    if covered_entities != expected_ev:
        fail(errors, f"Entities missing page components: {sorted(expected_ev - covered_entities)}")
    if wired_actions != declared_eas:
        fail(errors, f"Entity actions not wired to any page component: {sorted(declared_eas - wired_actions)}")

    # 6. Validate assets
    assets_idx = json.loads((ASSET_DIR / "index.json").read_text(encoding="utf-8"))
    for af in assets_idx["files"]:
        ap = DEF_DIR / af["path"]
        if not ap.exists():
            fail(errors, f"Asset missing: {ap}")
            continue
        data = ap.read_bytes()
        if len(data) != af["size"] or sha256_bytes(data) != af["digest"]:
            fail(errors, f"Asset digest/size mismatch: {af['path']}")

    # 7. Validate unpacked package, checksums, and ZIP round-trip
    checksums = json.loads((UNPACKED_DIR / "checksums.json").read_text(encoding="utf-8"))
    zip_path = PKG_DIR / "package.zip"
    if not zip_path.exists():
        fail(errors, "package/package.zip missing")
        return errors

    with zipfile.ZipFile(zip_path, "r") as zf:
        z_names = sorted(zf.namelist())
        u_names = sorted(p.relative_to(UNPACKED_DIR).as_posix() for p in UNPACKED_DIR.rglob("*") if p.is_file())
        if z_names != u_names:
            fail(errors, f"ZIP members differ from unpacked: {set(z_names) ^ set(u_names)}")
        for nm in z_names:
            if zf.read(nm) != (UNPACKED_DIR / nm).read_bytes():
                fail(errors, f"ZIP content mismatch for {nm}")

    for entry in checksums["files"]:
        p = UNPACKED_DIR / entry["path"]
        if not p.exists():
            fail(errors, f"Checksums entry missing: {entry['path']}")
            continue
        data = p.read_bytes()
        if len(data) != entry["size"] or sha256_bytes(data) != entry["digest"]:
            fail(errors, f"Checksum mismatch: {entry['path']}")

    # Check SHA256SUMS matches package.zip
    expected_sum = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    sums_txt = (PKG_DIR / "SHA256SUMS").read_text(encoding="utf-8").strip()
    if sums_txt != f"{expected_sum}  package.zip":
        fail(errors, f"SHA256SUMS mismatch: {sums_txt!r}")

    # Check package.json digests and multi-file pages pointer match source-checks.json
    pkg_manifest = json.loads((UNPACKED_DIR / "package.json").read_text(encoding="utf-8"))
    if pkg_manifest["content"].get("pages") != "application/pages/index.json":
        fail(errors, f"package.json content.pages must be 'application/pages/index.json', got {pkg_manifest['content'].get('pages')!r}")
    src_checks = json.loads((PKG_DIR / "source-checks.json").read_text(encoding="utf-8"))
    for k in ("modelDigest", "artifactDigest", "pageDigest", "functionBlocksDigest"):
        if pkg_manifest["content"][k] != src_checks[k]:
            fail(errors, f"Digest mismatch {k}: manifest vs source-checks")
    if assets_idx.get("files") and pkg_manifest["content"]["artifactDigest"] == pkg_manifest["content"]["modelDigest"]:
        fail(errors, "package.json artifactDigest must differ from modelDigest when assets are present")

    # Verify sourceSHA256 covers current definition/ bytes
    for rel, expected_h in src_checks["sourceSHA256"].items():
        p = ROOT / rel
        if not p.exists():
            fail(errors, f"sourceSHA256 file missing: {rel}")
        elif hashlib.sha256(p.read_bytes()).hexdigest() != expected_h:
            fail(errors, f"sourceSHA256 drift detected: {rel}")

    return errors


def main() -> None:
    errs = validate()
    if errs:
        print(f"VALIDATION FAILED ({len(errs)} issues):")
        for e in errs:
            print(f"  - {e}")
        sys.exit(1)
    sc = json.loads((PKG_DIR / "source-checks.json").read_text(encoding="utf-8"))
    print(
        f"VALIDATION PASSED: {sc['entityCount']} entities, {sc['fieldCount']} fields, "
        f"{sc['entityActionCount']} entityActions, {sc['appActionCount']} appActions, "
        f"{sc['functionBlockCount']} blocks, {sc['pageCount']} pages, "
        f"{sc['dataSourceCount']} dataSources, {sc['templateCount']} CAS templates, "
        f"{sc['assetCount']} assets; ZIP & checksums verified."
    )


if __name__ == "__main__":
    main()
