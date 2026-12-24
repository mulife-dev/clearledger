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
ALLOWED_MUTATION_OPS = {"insert", "update", "adjust"}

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

        for act in wr.get("actions", []):
            akey = act["key"]
            declared_eas.add((f"{pkg_path}/{name}", akey))
            if act.get("to") not in ("", None) and valid_states and act["to"] not in valid_states:
                fail(errors, f"{name}.{akey}: to state {act['to']} not in {valid_states}")
            eff = act.get("scriptEffect")
            if eff:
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
                    for op in wt["operations"]:
                        if op not in ALLOWED_MUTATION_OPS:
                            fail(errors, f"{name}.{akey}: forbidden mutation op {op!r} on {wn}")
                    for wf in wt["fields"]:
                        if wf not in field_map_by_ent[wn]:
                            fail(errors, f"{name}.{akey}: unknown writeTarget field {wn}.{wf}")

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
        if eff.get("scriptKey") not in block_keys:
            fail(errors, f"AppAction {aa['key']}: unknown scriptKey {eff.get('scriptKey')}")
        if eff.get("writeTargets"):
            fail(errors, f"AppAction {aa['key']}: expected read-only empty writeTargets")

    # 5. Validate pages definition
    pages = json.loads((PAGE_DIR / "definition.json").read_text(encoding="utf-8"))
    if pages.get("schemaVersion") != "magic.application-ui/v1":
        fail(errors, "Invalid pages schemaVersion")
    page_keys = {p["key"] for p in pages["pages"]}
    for grp in pages["navigation"]:
        for ch in grp["children"]:
            if ch not in page_keys:
                fail(errors, f"Navigation references missing page {ch}")

    ds_map = {ds["key"]: ds for ds in pages["dataSources"]}
    for ds in pages["dataSources"]:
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

    for pg in pages["pages"]:
        for ta in pg.get("toolbarActions", []):
            if ta not in meta_aas:
                fail(errors, f"Page {pg['key']}: unknown toolbarAction {ta}")
        for comp in pg.get("components", []):
            for dsk in comp.get("dataSources", []):
                if dsk not in ds_map:
                    fail(errors, f"Page {pg['key']}.{comp['key']}: unknown dataSource {dsk}")
            props = comp.get("properties", {})
            for ak in props.get("actions", []):
                if "." in ak:
                    en, a = ak.split(".", 1)
                    if (f"{pkg_path}/{en}", a) not in declared_eas:
                        fail(errors, f"Page {pg['key']}.{comp['key']}: unknown action {ak}")
            for link_k in ("detailPage", "createPage", "editorPage"):
                if props.get(link_k) and props[link_k] not in page_keys:
                    fail(errors, f"Page {pg['key']}.{comp['key']}: {link_k}={props[link_k]} missing")

    expected_ev = {f"{pkg_path}/{n}" for n in entities}
    actual_ev = set(pages.get("entityViews", {}).keys())
    if actual_ev != expected_ev:
        fail(errors, f"entityViews mismatch: missing={expected_ev - actual_ev}, extra={actual_ev - expected_ev}")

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

    # Check package.json digests match source-checks.json
    pkg_manifest = json.loads((UNPACKED_DIR / "package.json").read_text(encoding="utf-8"))
    src_checks = json.loads((PKG_DIR / "source-checks.json").read_text(encoding="utf-8"))
    for k in ("modelDigest", "artifactDigest", "pageDigest", "functionBlocksDigest"):
        if pkg_manifest["content"][k] != src_checks[k]:
            fail(errors, f"Digest mismatch {k}: manifest vs source-checks")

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
