package block

import (
	"context"

	"github.com/muidea/magicBase/internal/modules/blocks/interpreter/pkg/helper"
)

func Handle(ctx context.Context, input map[string]any, output map[string]any) error {
	if err := ctx.Err(); err != nil {
		return err
	}
	record, ok := input["record"].(map[string]any)
	if !ok {
		return failBusiness(output, "ERR_INVALID_INPUT", "缺少库存余额记录", nil)
	}
	warehouseID := extractRefID(record["warehouseId"])
	skuID := extractRefID(record["skuId"])
	if warehouseID == "" || skuID == "" {
		return failBusiness(output, "ERR_INVALID_INPUT", "缺少 warehouseId 或 skuId", nil)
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
		return failBusiness(output, "ERR_INVALID_STATE", "SKU 缺少所属款式 spuId", map[string]any{"skuId": skuID})
	}

	spuRow := map[string]any{}
	if err := helper.QueryEntityValue(ctx, map[string]any{
		"_entityName":    "spuStyle",
		"_entityPkgPath": "/clearLedger",
		"id":             spuID,
	}, spuRow); err != nil {
		return err
	}

	allSKUs, _, err := helper.FilterEntityValue(ctx, map[string]any{
		"_entityName":    "skuItem",
		"_entityPkgPath": "/clearLedger",
		"params":         map[string]any{"spuId": spuID},
		"pagination":     map[string]any{"pageNum": 1, "pageSize": 100},
	})
	if err != nil {
		return err
	}
	skuByID := map[string]map[string]any{}
	skuIDs := make([]string, 0, len(allSKUs))
	skuSeen := map[string]bool{}
	for _, s := range allSKUs {
		if extractRefID(s["spuId"]) == spuID {
			id := extractRefID(s["id"])
			skuByID[id] = s
			skuIDs = appendUnique(skuIDs, skuSeen, id)
		}
	}

	rows := make([]map[string]any, 0)
	if len(skuIDs) > 0 {
		allBalances, _, err := helper.FilterEntityValue(ctx, map[string]any{
			"_entityName":    "inventoryBalance",
			"_entityPkgPath": "/clearLedger",
			"params":         map[string]any{"warehouseId": warehouseID},
			"in":             map[string]any{"skuId": skuIDs},
			"pagination":     map[string]any{"pageNum": 1, "pageSize": 100},
		})
		if err != nil {
			return err
		}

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
