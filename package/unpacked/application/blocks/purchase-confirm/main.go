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
	if toStringVal(input["action"]) != "confirm" {
		output["mutations"] = []map[string]any{}
		return nil
	}
	record, ok := input["record"].(map[string]any)
	if !ok {
		return failBusiness(output, "ERR_INVALID_INPUT", "缺少采购单记录", nil)
	}
	poID := extractRefID(record["id"])
	poNo := toStringVal(record["poNo"])
	storeID := extractRefID(record["storeId"])
	warehouseID := extractRefID(record["warehouseId"])
	supplierID := extractRefID(record["supplierId"])
	bizDate := toStringVal(record["bizDate"])
	if poID == "" || storeID == "" || warehouseID == "" || supplierID == "" {
		return failBusiness(output, "ERR_INVALID_INPUT", "采购单缺少主键或组织/供应商关联", nil)
	}

	periods, _, err := helper.FilterEntityValue(ctx, map[string]any{
		"_entityName":    "accountingPeriod",
		"_entityPkgPath": "/clearLedger",
		"params":         map[string]any{"storeId": storeID},
		"pagination":     map[string]any{"pageNum": 1, "pageSize": 200},
	})
	if err != nil {
		return err
	}
	if code, msg := isPeriodLocked(periods, storeID, bizDate); code != "" {
		return failBusiness(output, code, msg, map[string]any{"storeId": storeID, "bizDate": bizDate})
	}

	allLines, _, err := helper.FilterEntityValue(ctx, map[string]any{
		"_entityName":    "purchaseLine",
		"_entityPkgPath": "/clearLedger",
		"params":         map[string]any{"purchaseOrderId": poID},
		"pagination":     map[string]any{"pageNum": 1, "pageSize": 200},
	})
	if err != nil {
		return err
	}
	lines := make([]map[string]any, 0, len(allLines))
	skuIDs := make([]string, 0, len(allLines))
	skuSeen := map[string]bool{}
	for _, line := range allLines {
		if extractRefID(line["purchaseOrderId"]) == poID {
			lines = append(lines, line)
			if toStringVal(line["lineMode"]) == "exact_sku" {
				skuIDs = appendUnique(skuIDs, skuSeen, extractRefID(line["skuId"]))
			}
		}
	}
	if len(lines) == 0 {
		return failBusiness(output, "ERR_INVALID_INPUT", "采购单不含明细行", map[string]any{"purchaseOrderId": poID})
	}
	if len(lines) > 50 {
		return failBusiness(output, "ERR_BATCH_LIMIT_EXCEEDED", fmt.Sprintf("单批采购明细超过 50 行上限（当前 %d 行）", len(lines)), map[string]any{"lineCount": len(lines), "limit": 50})
	}

	balBySKU := map[string]map[string]any{}
	if len(skuIDs) > 0 {
		allBalances, _, err := helper.FilterEntityValue(ctx, map[string]any{
			"_entityName":    "inventoryBalance",
			"_entityPkgPath": "/clearLedger",
			"params":         map[string]any{"warehouseId": warehouseID, "binCode": "DEFAULT"},
			"in":             map[string]any{"skuId": skuIDs},
			"pagination":     map[string]any{"pageNum": 1, "pageSize": 200},
		})
		if err != nil {
			return err
		}
		for _, b := range allBalances {
			if extractRefID(b["warehouseId"]) == warehouseID && toStringVal(b["binCode"]) == "DEFAULT" {
				balBySKU[extractRefID(b["skuId"])] = b
			}
		}
	}

	supplierRow := map[string]any{}
	if err := helper.QueryEntityValue(ctx, map[string]any{
		"_entityName":    "party",
		"_entityPkgPath": "/clearLedger",
		"id":             supplierID,
	}, supplierRow); err != nil {
		return err
	}

	mutations := make([]map[string]any, 0, len(lines)*2+1)
	var confirmedAmount int64
	seqBase := poNo
	if seqBase == "" {
		seqBase = poID
	}

	inTransitDelta := map[string]int64{}
	inTransitOrder := make([]string, 0)

	for i, line := range lines {
		orderedQty, err := toInt64Val(line["orderedQty"])
		if err != nil || orderedQty <= 0 {
			return failBusiness(output, "ERR_INVALID_INPUT", fmt.Sprintf("第 %d 行订货数量必须为正整数", i+1), map[string]any{"lineIndex": i + 1})
		}
		unitPrice, hasPrice, err := toOptInt64(line["unitPriceCents"])
		if err != nil || (hasPrice && unitPrice < 0) {
			return failBusiness(output, "ERR_INVALID_INPUT", fmt.Sprintf("第 %d 行进价非法", i+1), map[string]any{"lineIndex": i + 1})
		}
		if hasPrice {
			confirmedAmount += orderedQty * unitPrice
		}
		if toStringVal(line["lineMode"]) == "exact_sku" {
			skuID := extractRefID(line["skuId"])
			if skuID == "" {
				continue
			}
			bal, ok := balBySKU[skuID]
			if !ok {
				continue
			}
			if _, exists := inTransitDelta[skuID]; !exists {
				inTransitOrder = append(inTransitOrder, skuID)
			}
			inTransitDelta[skuID] += orderedQty
			before, _ := toInt64Val(bal["purchaseInTransit"])
			unitCostOut := int64(0)
			if hasPrice {
				unitCostOut = unitPrice
			}
			mutations = append(mutations, map[string]any{
				"entity":    "/clearLedger/inventoryLedger",
				"operation": "insert",
				"fields": map[string]any{
					"ledgerNo":      fmt.Sprintf("LED-%s-IT-%d", seqBase, i+1),
					"warehouseId":   map[string]any{"id": warehouseID},
					"skuId":         map[string]any{"id": skuID},
					"binCode":       "DEFAULT",
					"bucket":        "purchase_in_transit",
					"deltaQty":      orderedQty,
					"balanceBefore": before,
					"balanceAfter":  before + orderedQty,
					"refType":       "purchase_receipt",
					"refCode":       seqBase,
					"unitCostCents": unitCostOut,
					"bizDate":       bizDate,
				},
			})
		}
	}

	for _, skuID := range inTransitOrder {
		bal := balBySKU[skuID]
		mutations = append(mutations, map[string]any{
			"entity":          "/clearLedger/inventoryBalance",
			"operation":       "adjust",
			"id":              extractRefID(bal["id"]),
			"expectedVersion": toStringVal(bal["version"]),
			"adjustments": []map[string]any{
				{"field": "purchaseInTransit", "delta": inTransitDelta[skuID], "min": int64(0), "max": int64(999999999)},
			},
		})
	}

	if confirmedAmount > 0 {
		mutations = append(mutations, map[string]any{
			"entity":          "/clearLedger/party",
			"operation":       "adjust",
			"id":              supplierID,
			"expectedVersion": toStringVal(supplierRow["version"]),
			"adjustments": []map[string]any{
				{"field": "apBalanceCents", "delta": confirmedAmount, "min": int64(-999999999999), "max": int64(999999999999)},
			},
		})
	}

	output["mutations"] = mutations
	output["result"] = map[string]any{
		"poNo":                 seqBase,
		"lineCount":            len(lines),
		"confirmedAmountCents": confirmedAmount,
	}
	return nil
}
