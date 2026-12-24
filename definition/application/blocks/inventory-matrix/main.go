package block

import (
	"context"
	"fmt"

	"github.com/muidea/magicBase/internal/modules/blocks/interpreter/pkg/helper"
)

func Handle(ctx context.Context, input map[string]any, output map[string]any) error {
	if err := ctx.Err(); err != nil {
		return err
	}
	record, ok := input["record"].(map[string]any)
	if !ok {
		return fmt.Errorf("ERR_INVALID_INPUT: 缺少库存余额记录")
	}
	warehouseID := extractRefID(record["warehouseId"])
	skuID := extractRefID(record["skuId"])
	if warehouseID == "" || skuID == "" {
		return fmt.Errorf("ERR_INVALID_INPUT: 缺少 warehouseId 或 skuId")
	}

	skuRow := map[string]any{}
	if err := helper.QueryEntityValue(ctx, map[string]any{
		"_entityName":    "skuItem",
		"_entityPkgPath": "/clearLedger",
		"id":             skuID,
	}, skuRow); err != nil {
		return err
	}
	spuID := extractRefID(skuRow["spuId"])
	if spuID == "" {
		return fmt.Errorf("ERR_INVALID_STATE: SKU %s 缺少所属款式 spuId", skuID)
	}

	spuRow := map[string]any{}
	if err := helper.QueryEntityValue(ctx, map[string]any{
		"_entityName":    "spuStyle",
		"_entityPkgPath": "/clearLedger",
		"id":             spuID,
	}, spuRow); err != nil {
		return err
	}

	// MP-02 upgrade hook: pass params filter for spuId
	allSKUs, _, err := helper.FilterEntityValue(ctx, map[string]any{
		"_entityName":    "skuItem",
		"_entityPkgPath": "/clearLedger",
		"_pageNum":       1,
		"_pageSize":      100,
	})
	if err != nil {
		return err
	}
	skuByID := map[string]map[string]any{}
	for _, s := range allSKUs {
		if extractRefID(s["spuId"]) == spuID {
			skuByID[extractRefID(s["id"])] = s
		}
	}

	// MP-02 upgrade hook: pass params filter for warehouseId
	allBalances, _, err := helper.FilterEntityValue(ctx, map[string]any{
		"_entityName":    "inventoryBalance",
		"_entityPkgPath": "/clearLedger",
		"_pageNum":       1,
		"_pageSize":      100,
	})
	if err != nil {
		return err
	}

	rows := make([]map[string]any, 0)
	for _, b := range allBalances {
		if extractRefID(b["warehouseId"]) != warehouseID {
			continue
		}
		sid := extractRefID(b["skuId"])
		sku, ok := skuByID[sid]
		if !ok {
			continue
		}
		rows = append(rows, map[string]any{
			"skuId":                sid,
			"skuCode":              toStringVal(sku["skuCode"]),
			"color":                toStringVal(sku["colorName"]),
			"sizeSystem":           toStringVal(sku["sizeSystem"]),
			"sizeRaw":              toStringVal(sku["sizeRaw"]),
			"binCode":              toStringVal(b["binCode"]),
			"onHandGood":           toInt64Val(b["onHandGood"]),
			"reservedQty":          toInt64Val(b["reservedQty"]),
			"availableQty":         toInt64Val(b["availableQty"]),
			"pendingShipQty":       toInt64Val(b["pendingShipQty"]),
			"purchaseInTransit":    toInt64Val(b["purchaseInTransit"]),
			"transferInTransit":    toInt64Val(b["transferInTransit"]),
			"returnPendingInspect": toInt64Val(b["returnPendingInspect"]),
			"defectiveQty":         toInt64Val(b["defectiveQty"]),
			"borrowedInQty":        toInt64Val(b["borrowedInQty"]),
			"lentOutQty":           toInt64Val(b["lentOutQty"]),
			"negativeDebtQty":      toInt64Val(b["negativeDebtQty"]),
		})
		if len(rows) >= 40 {
			break
		}
	}

	output["mutations"] = []map[string]any{}
	output["result"] = map[string]any{
		"spuId":       spuID,
		"styleCode":   toStringVal(spuRow["styleCode"]),
		"styleName":   toStringVal(spuRow["name"]),
		"warehouseId": warehouseID,
		"cellCount":   len(rows),
		"cells":       rows,
	}
	return nil
}
