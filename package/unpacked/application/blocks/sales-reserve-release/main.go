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
	action := toStringVal(input["action"])
	if action != "confirm" && action != "cancel" {
		output["mutations"] = []map[string]any{}
		return nil
	}
	record, ok := input["record"].(map[string]any)
	if !ok {
		return failBusiness(output, "ERR_INVALID_INPUT", "缺少销售单记录", nil)
	}
	soID := extractRefID(record["id"])
	soNo := toStringVal(record["soNo"])
	storeID := extractRefID(record["storeId"])
	warehouseID := extractRefID(record["warehouseId"])
	customerID := extractRefID(record["customerId"])
	bizDate := toStringVal(record["bizDate"])
	priorStatus := toStringVal(record["status"])
	headerDiscount, _ := toInt64Val(record["headerDiscountCents"])
	if soID == "" || storeID == "" || warehouseID == "" || customerID == "" {
		return failBusiness(output, "ERR_INVALID_INPUT", "销售单缺少主键或仓店/客户关联", nil)
	}

	// Cancel on draft or parked order touches ZERO inventory (Six-state decoupling).
	if action == "cancel" && (priorStatus == "draft" || priorStatus == "parked") {
		output["mutations"] = []map[string]any{}
		output["result"] = map[string]any{
			"action":      "cancel",
			"soNo":        soNo,
			"priorStatus": priorStatus,
			"releasedQty": int64(0),
		}
		return nil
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
		"_entityName":    "salesLine",
		"_entityPkgPath": "/clearLedger",
		"params":         map[string]any{"salesOrderId": soID},
		"pagination":     map[string]any{"pageNum": 1, "pageSize": 200},
	})
	if err != nil {
		return err
	}
	lines := make([]map[string]any, 0, len(allLines))
	skuIDs := make([]string, 0, len(allLines))
	skuSeen := map[string]bool{}
	for _, l := range allLines {
		if extractRefID(l["salesOrderId"]) == soID {
			lines = append(lines, l)
			skuIDs = appendUnique(skuIDs, skuSeen, extractRefID(l["skuId"]))
		}
	}
	if len(lines) == 0 {
		return failBusiness(output, "ERR_INVALID_INPUT", "销售单不含明细行", map[string]any{"salesOrderId": soID})
	}
	if len(lines) > 50 {
		return failBusiness(output, "ERR_BATCH_LIMIT_EXCEEDED", fmt.Sprintf("单批销售明细超过 50 行上限（当前 %d 行）", len(lines)), map[string]any{"lineCount": len(lines), "limit": 50})
	}

	warehouseRow := map[string]any{}
	if err := helper.QueryEntityValue(ctx, map[string]any{
		"_entityName":    "warehouse",
		"_entityPkgPath": "/clearLedger",
		"id":             warehouseID,
	}, warehouseRow); err != nil {
		return err
	}
	customerRow := map[string]any{}
	if err := helper.QueryEntityValue(ctx, map[string]any{
		"_entityName":    "party",
		"_entityPkgPath": "/clearLedger",
		"id":             customerID,
	}, customerRow); err != nil {
		return err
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

	seqBase := soNo
	if seqBase == "" {
		seqBase = soID
	}

	if action == "cancel" {
		// Release reservation for confirmed sales order.
		releaseBySKU := map[string]int64{}
		skuOrder := make([]string, 0)
		var totalReleased int64
		var releaseNet int64
		mutations := make([]map[string]any, 0, len(lines)*2+2)

		for i, l := range lines {
			skuID := extractRefID(l["skuId"])
			qty, _ := toInt64Val(l["qty"])
			shipped, _ := toInt64Val(l["shippedQty"])
			cancelled, _ := toInt64Val(l["cancelledQty"])
			rem := qty - shipped - cancelled
			if rem <= 0 {
				continue
			}
			bal, ok := balBySKU[skuID]
			if !ok {
				return failBusiness(output, "ERR_INVALID_STATE", fmt.Sprintf("SKU %s 缺少库存余额记录", skuID), map[string]any{"skuId": skuID})
			}
			if _, exists := releaseBySKU[skuID]; !exists {
				skuOrder = append(skuOrder, skuID)
			}
			releaseBySKU[skuID] += rem
			totalReleased += rem
			allocNet, _ := toInt64Val(l["allocatedNetCents"])
			if qty > 0 {
				releaseNet += (allocNet * rem) / qty
			}
			beforeRes, _ := toInt64Val(bal["reservedQty"])
			mutations = append(mutations, map[string]any{
				"entity":    "/clearLedger/inventoryLedger",
				"operation": "insert",
				"fields": map[string]any{
					"ledgerNo":      fmt.Sprintf("LED-%s-REL-%d", seqBase, i+1),
					"warehouseId":   map[string]any{"id": warehouseID},
					"skuId":         map[string]any{"id": skuID},
					"binCode":       "DEFAULT",
					"bucket":        "reserved",
					"deltaQty":      -rem,
					"balanceBefore": beforeRes,
					"balanceAfter":  maxInt64(0, beforeRes-rem),
					"refType":       "sales_release",
					"refCode":       seqBase,
					"unitCostCents": int64(0),
					"bizDate":       bizDate,
				},
			})
			mutations = append(mutations, map[string]any{
				"entity":          "/clearLedger/salesLine",
				"operation":       "update",
				"id":              extractRefID(l["id"]),
				"expectedVersion": toStringVal(l["version"]),
				"fields": map[string]any{
					"cancelledQty": cancelled + rem,
				},
			})
		}

		for _, skuID := range skuOrder {
			bal := balBySKU[skuID]
			onHand, _ := toInt64Val(bal["onHandGood"])
			reserved, _ := toInt64Val(bal["reservedQty"])
			pendingShip, _ := toInt64Val(bal["pendingShipQty"])
			rel := releaseBySKU[skuID]
			newRes := maxInt64(0, reserved-rel)
			newPending := maxInt64(0, pendingShip-rel)
			newAvail := maxInt64(0, onHand-newRes)
			newDebt := maxInt64(0, newRes-onHand)
			mutations = append(mutations, map[string]any{
				"entity":          "/clearLedger/inventoryBalance",
				"operation":       "update",
				"id":              extractRefID(bal["id"]),
				"expectedVersion": toStringVal(bal["version"]),
				"fields": map[string]any{
					"reservedQty":     newRes,
					"pendingShipQty":  newPending,
					"availableQty":    newAvail,
					"negativeDebtQty": newDebt,
					"status":          balanceStatus(onHand, newRes, newDebt),
				},
			})
		}

		if releaseNet > 0 {
			mutations = append(mutations, map[string]any{
				"entity":          "/clearLedger/party",
				"operation":       "adjust",
				"id":              customerID,
				"expectedVersion": toStringVal(customerRow["version"]),
				"adjustments": []map[string]any{
					{"field": "arBalanceCents", "delta": -releaseNet, "min": int64(-999999999999), "max": int64(999999999999)},
				},
			})
		}
		if totalReleased > 0 {
			mutations = append(mutations, map[string]any{
				"entity":          "/clearLedger/warehouse",
				"operation":       "adjust",
				"id":              warehouseID,
				"expectedVersion": toStringVal(warehouseRow["version"]),
				"adjustments": []map[string]any{
					{"field": "ledgerSeq", "delta": int64(1), "min": int64(0), "max": int64(999999999)},
				},
			})
		}
		output["mutations"] = mutations
		output["result"] = map[string]any{
			"action":      "cancel",
			"soNo":        seqBase,
			"priorStatus": priorStatus,
			"releasedQty": totalReleased,
		}
		return nil
	}

	// Confirm action: read storePolicy and partyPriceMemory.
	policies, _, err := helper.FilterEntityValue(ctx, map[string]any{
		"_entityName":    "storePolicy",
		"_entityPkgPath": "/clearLedger",
		"params":         map[string]any{"storeId": storeID},
		"pagination":     map[string]any{"pageNum": 1, "pageSize": 200},
	})
	if err != nil {
		return err
	}
	allowNegative := false
	for _, p := range policies {
		if extractRefID(p["storeId"]) == storeID {
			allowNegative = toBoolVal(p["allowNegativeStock"])
			break
		}
	}

	memBySKU := map[string]map[string]any{}
	if len(skuIDs) > 0 {
		memRows, _, err := helper.FilterEntityValue(ctx, map[string]any{
			"_entityName":    "partyPriceMemory",
			"_entityPkgPath": "/clearLedger",
			"params":         map[string]any{"partyId": customerID},
			"in":             map[string]any{"skuId": skuIDs},
			"pagination":     map[string]any{"pageNum": 1, "pageSize": 200},
		})
		if err != nil {
			return err
		}
		for _, mr := range memRows {
			if extractRefID(mr["partyId"]) == customerID {
				memBySKU[extractRefID(mr["skuId"])] = mr
			}
		}
	}

	subtotals := make([]int64, len(lines))
	lineIDs := make([]string, len(lines))
	var gross int64
	for i, l := range lines {
		lineIDs[i] = extractRefID(l["id"])
		qty, err := toInt64Val(l["qty"])
		if err != nil || qty <= 0 {
			return failBusiness(output, "ERR_INVALID_INPUT", fmt.Sprintf("第 %d 行销售数量必须为正整数", i+1), map[string]any{"lineIndex": i + 1})
		}
		if toBoolVal(l["isGift"]) {
			subtotals[i] = 0
			continue
		}
		dealPrice, err := toInt64Val(l["dealPriceCents"])
		if err != nil || dealPrice < 0 {
			return failBusiness(output, "ERR_INVALID_INPUT", fmt.Sprintf("第 %d 行成交单价非法", i+1), map[string]any{"lineIndex": i + 1})
		}
		subtotals[i] = qty * dealPrice
		gross += subtotals[i]
	}

	discounts, dCode, dMsg := allocateHeaderDiscount(subtotals, lineIDs, headerDiscount)
	if dCode != "" {
		return failBusiness(output, dCode, dMsg, map[string]any{"grossCents": gross, "discountCents": headerDiscount})
	}

	// Validate stock availability / negative stock policy across aggregated SKUs.
	reserveBySKU := map[string]int64{}
	skuOrder := make([]string, 0)
	for _, l := range lines {
		skuID := extractRefID(l["skuId"])
		qty, _ := toInt64Val(l["qty"])
		if skuID == "" {
			return failBusiness(output, "ERR_INVALID_INPUT", "销售明细缺少 SKU", nil)
		}
		if _, ok := balBySKU[skuID]; !ok {
			return failBusiness(output, "ERR_NEGATIVE_STOCK_BLOCKED", fmt.Sprintf("SKU %s 无库存余额记录", skuID), map[string]any{"skuId": skuID})
		}
		if _, exists := reserveBySKU[skuID]; !exists {
			skuOrder = append(skuOrder, skuID)
		}
		reserveBySKU[skuID] += qty
	}

	negBySKU := map[string]bool{}
	for _, skuID := range skuOrder {
		bal := balBySKU[skuID]
		onHand, _ := toInt64Val(bal["onHandGood"])
		reserved, _ := toInt64Val(bal["reservedQty"])
		avail := maxInt64(0, onHand-reserved)
		need := reserveBySKU[skuID]
		if !allowNegative && avail < need {
			return failBusiness(output, "ERR_NEGATIVE_STOCK_BLOCKED", fmt.Sprintf("SKU %s 可用库存 %d 不足，需要 %d", skuID, avail, need), map[string]any{"skuId": skuID, "availableQty": avail, "requiredQty": need})
		}
		if reserved+need > onHand {
			negBySKU[skuID] = true
		}
	}

	mutations := make([]map[string]any, 0, len(lines)*4+2)
	memUpsert := map[string]int64{}
	memOrder := make([]string, 0)

	for i, l := range lines {
		skuID := extractRefID(l["skuId"])
		qty, _ := toInt64Val(l["qty"])
		bal := balBySKU[skuID]
		avgCost, _ := toInt64Val(bal["movingAvgCostCents"])
		beforeRes, _ := toInt64Val(bal["reservedQty"])
		allocNet := subtotals[i] - discounts[i]

		mutations = append(mutations, map[string]any{
			"entity":          "/clearLedger/salesLine",
			"operation":       "update",
			"id":              lineIDs[i],
			"expectedVersion": toStringVal(l["version"]),
			"fields": map[string]any{
				"allocatedNetCents":     allocNet,
				"unitCostSnapshotCents": avgCost,
				"negativeStockFlag":     negBySKU[skuID],
			},
		})
		mutations = append(mutations, map[string]any{
			"entity":    "/clearLedger/inventoryLedger",
			"operation": "insert",
			"fields": map[string]any{
				"ledgerNo":      fmt.Sprintf("LED-%s-RS-%d", seqBase, i+1),
				"warehouseId":   map[string]any{"id": warehouseID},
				"skuId":         map[string]any{"id": skuID},
				"binCode":       "DEFAULT",
				"bucket":        "reserved",
				"deltaQty":      qty,
				"balanceBefore": beforeRes,
				"balanceAfter":  beforeRes + qty,
				"refType":       "sales_reserve",
				"refCode":       seqBase,
				"unitCostCents": avgCost,
				"bizDate":       bizDate,
			},
		})

		if !toBoolVal(l["isGift"]) {
			dp, _ := toInt64Val(l["dealPriceCents"])
			if dp > 0 {
				if _, exists := memUpsert[skuID]; !exists {
					memOrder = append(memOrder, skuID)
				}
				memUpsert[skuID] = dp
			}
		}
	}

	for _, skuID := range skuOrder {
		bal := balBySKU[skuID]
		onHand, _ := toInt64Val(bal["onHandGood"])
		reserved, _ := toInt64Val(bal["reservedQty"])
		pendingShip, _ := toInt64Val(bal["pendingShipQty"])
		add := reserveBySKU[skuID]
		newRes := reserved + add
		newPending := pendingShip + add
		newAvail := maxInt64(0, onHand-newRes)
		newDebt := maxInt64(0, newRes-onHand)
		mutations = append(mutations, map[string]any{
			"entity":          "/clearLedger/inventoryBalance",
			"operation":       "update",
			"id":              extractRefID(bal["id"]),
			"expectedVersion": toStringVal(bal["version"]),
			"fields": map[string]any{
				"reservedQty":     newRes,
				"pendingShipQty":  newPending,
				"availableQty":    newAvail,
				"negativeDebtQty": newDebt,
				"status":          balanceStatus(onHand, newRes, newDebt),
			},
		})
	}

	for _, skuID := range memOrder {
		price := memUpsert[skuID]
		if existing, ok := memBySKU[skuID]; ok {
			mutations = append(mutations, map[string]any{
				"entity":          "/clearLedger/partyPriceMemory",
				"operation":       "update",
				"id":              extractRefID(existing["id"]),
				"expectedVersion": toStringVal(existing["version"]),
				"fields": map[string]any{
					"lastUnitPriceCents": price,
					"lastOrderCode":      seqBase,
				},
			})
		} else {
			mutations = append(mutations, map[string]any{
				"entity":    "/clearLedger/partyPriceMemory",
				"operation": "insert",
				"fields": map[string]any{
					"memoryKey":          fmt.Sprintf("%s|%s", customerID, skuID),
					"partyId":            map[string]any{"id": customerID},
					"skuId":              map[string]any{"id": skuID},
					"lastUnitPriceCents": price,
					"lastOrderCode":      seqBase,
				},
			})
		}
	}

	netCents := gross - headerDiscount
	if netCents > 0 {
		mutations = append(mutations, map[string]any{
			"entity":          "/clearLedger/party",
			"operation":       "adjust",
			"id":              customerID,
			"expectedVersion": toStringVal(customerRow["version"]),
			"adjustments": []map[string]any{
				{"field": "arBalanceCents", "delta": netCents, "min": int64(-999999999999), "max": int64(999999999999)},
			},
		})
	}
	mutations = append(mutations, map[string]any{
		"entity":          "/clearLedger/warehouse",
		"operation":       "adjust",
		"id":              warehouseID,
		"expectedVersion": toStringVal(warehouseRow["version"]),
		"adjustments": []map[string]any{
			{"field": "ledgerSeq", "delta": int64(1), "min": int64(0), "max": int64(999999999)},
		},
	})

	output["mutations"] = mutations
	output["result"] = map[string]any{
		"action":        "confirm",
		"soNo":          seqBase,
		"grossCents":    gross,
		"discountCents": headerDiscount,
		"netCents":      netCents,
		"lineCount":     len(lines),
	}
	return nil
}
