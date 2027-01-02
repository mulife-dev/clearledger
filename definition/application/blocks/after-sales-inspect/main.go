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
	if toStringVal(input["action"]) != "inspect-goods" {
		output["mutations"] = []map[string]any{}
		return nil
	}
	record, ok := input["record"].(map[string]any)
	if !ok {
		return failBusiness(output, "ERR_INVALID_INPUT", "缺少售后单记录", nil)
	}
	asID := extractRefID(record["id"])
	asNo := toStringVal(record["asNo"])
	storeID := extractRefID(record["storeId"])
	warehouseID := extractRefID(record["warehouseId"])
	bizDate := toStringVal(record["bizDate"])
	asType := toStringVal(record["afterSalesType"])
	if asID == "" || storeID == "" || warehouseID == "" {
		return failBusiness(output, "ERR_INVALID_INPUT", "售后单缺少主键或仓店关联", nil)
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
		"_entityName":    "afterSaleLine",
		"_entityPkgPath": "/clearLedger",
		"params":         map[string]any{"afterSalesOrderId": asID},
		"pagination":     map[string]any{"pageNum": 1, "pageSize": 200},
	})
	if err != nil {
		return err
	}
	lines := make([]map[string]any, 0, len(allLines))
	skuIDs := make([]string, 0, len(allLines))
	skuSeen := map[string]bool{}
	originSLIDs := make([]string, 0, len(allLines))
	originSLSeen := map[string]bool{}
	for _, l := range allLines {
		if extractRefID(l["afterSalesOrderId"]) == asID {
			lines = append(lines, l)
			skuIDs = appendUnique(skuIDs, skuSeen, extractRefID(l["skuId"]))
			if toStringVal(l["direction"]) == "return_in" {
				originSLIDs = appendUnique(originSLIDs, originSLSeen, extractRefID(l["originSalesLineId"]))
			}
		}
	}

	// Refund-only allowance touches ZERO inventory.
	if asType == "refund_only_allowance" {
		var refundTotal int64
		for _, l := range lines {
			qty, _ := toInt64Val(l["qty"])
			unitRef, _ := toInt64Val(l["unitRefundCents"])
			refundTotal += qty * unitRef
		}
		if refundTotal == 0 {
			refundTotal, _ = toInt64Val(record["refundDueCents"])
		}
		// Primary record state transition (requested/awaiting_return -> inspected) runs BEFORE block mutations on live platform, bumping version N -> N+1.
		asExpVer := toStringVal(record["version"])
		if curVer, vErr := toInt64Val(record["version"]); vErr == nil && curVer > 0 {
			asExpVer = fmt.Sprintf("%d", curVer+1)
		}
		output["mutations"] = []map[string]any{
			{
				"entity":          "/clearLedger/afterSalesOrder",
				"operation":       "update",
				"id":              asID,
				"expectedVersion": asExpVer,
				"fields": map[string]any{
					"internalOffsetCents": int64(0),
					"refundDueCents":      refundTotal,
				},
			},
		}
		output["result"] = map[string]any{
			"afterSalesType":      asType,
			"inventoryMutated":    false,
			"internalOffsetCents": int64(0),
			"refundDueCents":      refundTotal,
		}
		return nil
	}

	if len(lines) == 0 {
		return failBusiness(output, "ERR_INVALID_INPUT", "退换售后单不含明细行", map[string]any{"afterSalesOrderId": asID})
	}
	if len(lines) > 50 {
		return failBusiness(output, "ERR_BATCH_LIMIT_EXCEEDED", fmt.Sprintf("单批售后明细超过 50 行上限（当前 %d 行）", len(lines)), map[string]any{"lineCount": len(lines), "limit": 50})
	}

	warehouseRow := map[string]any{}
	if err := helper.QueryEntityValue(ctx, map[string]any{
		"_entityName":    "warehouse",
		"_entityPkgPath": "/clearLedger",
		"id":             warehouseID,
	}, warehouseRow); err != nil {
		return err
	}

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

	salesLineByID := map[string]map[string]any{}
	if len(originSLIDs) > 0 {
		allSalesLines, _, err := helper.FilterEntityValue(ctx, map[string]any{
			"_entityName":    "salesLine",
			"_entityPkgPath": "/clearLedger",
			"in":             map[string]any{"id": originSLIDs},
			"pagination":     map[string]any{"pageNum": 1, "pageSize": 200},
		})
		if err != nil {
			return err
		}
		for _, sl := range allSalesLines {
			salesLineByID[extractRefID(sl["id"])] = sl
		}
	}

	type balAgg struct {
		addGood    int64
		addDefect  int64
		addReserve int64
	}
	aggBySKU := map[string]*balAgg{}
	skuOrder := make([]string, 0)
	retBySalesLine := map[string]int64{}
	slOrder := make([]string, 0)

	seqBase := asNo
	if seqBase == "" {
		seqBase = asID
	}
	var returnTotal int64
	var exchangeOutTotal int64
	mutations := make([]map[string]any, 0, len(lines)*2+3)

	ensureAgg := func(skuID string) *balAgg {
		agg, ok := aggBySKU[skuID]
		if !ok {
			agg = &balAgg{}
			aggBySKU[skuID] = agg
			skuOrder = append(skuOrder, skuID)
		}
		return agg
	}

	for i, l := range lines {
		dir := toStringVal(l["direction"])
		skuID := extractRefID(l["skuId"])
		qty, err := toInt64Val(l["qty"])
		if err != nil || qty <= 0 {
			return failBusiness(output, "ERR_INVALID_INPUT", fmt.Sprintf("第 %d 行售后数量必须为正整数", i+1), map[string]any{"lineIndex": i + 1})
		}
		unitRef, err := toInt64Val(l["unitRefundCents"])
		if err != nil || unitRef < 0 {
			return failBusiness(output, "ERR_INVALID_INPUT", fmt.Sprintf("第 %d 行售后单价非法", i+1), map[string]any{"lineIndex": i + 1})
		}
		bal, ok := balBySKU[skuID]
		if !ok {
			return failBusiness(output, "ERR_INVALID_STATE", fmt.Sprintf("SKU %s 缺少库存余额记录", skuID), map[string]any{"skuId": skuID})
		}

		if dir == "return_in" {
			originID := extractRefID(l["originSalesLineId"])
			origin, ok := salesLineByID[originID]
			if !ok {
				return failBusiness(output, "ERR_INVALID_INPUT", fmt.Sprintf("第 %d 行退货缺少原销售明细 %s", i+1, originID), map[string]any{"lineIndex": i + 1, "originSalesLineId": originID})
			}
			originQty, _ := toInt64Val(origin["qty"])
			shippedQty, _ := toInt64Val(origin["shippedQty"])
			returnedQty, _ := toInt64Val(origin["returnedQty"])
			allocNet, _ := toInt64Val(origin["allocatedNetCents"])
			if _, exists := retBySalesLine[originID]; !exists {
				slOrder = append(slOrder, originID)
			}
			retBySalesLine[originID] += qty
			if returnedQty+retBySalesLine[originID] > shippedQty {
				return failBusiness(output, "ERR_OVER_ALLOCATION", fmt.Sprintf("退货数量 %d 超过已发货上限 %d", returnedQty+retBySalesLine[originID], shippedQty), map[string]any{"returnedTotal": returnedQty + retBySalesLine[originID], "shippedQty": shippedQty})
			}
			// Cap refund strictly at pro-rata allocated net cents (anti-arbitrage).
			if originQty > 0 {
				maxRefund := (allocNet * qty) / originQty
				if unitRef*qty > maxRefund {
					return failBusiness(output, "ERR_REFUND_EXCEEDS_NET", fmt.Sprintf("申请退额 %d 超过原单分摊净额上限 %d", unitRef*qty, maxRefund), map[string]any{"requestedCents": unitRef * qty, "maxRefundCents": maxRefund})
				}
			}
			returnTotal += unitRef * qty
			costSnap, _ := toInt64Val(origin["unitCostSnapshotCents"])
			cond := toStringVal(l["inspectCondition"])
			agg := ensureAgg(skuID)
			if cond == "defective" {
				agg.addDefect += qty
				before, _ := toInt64Val(bal["defectiveQty"])
				mutations = append(mutations, map[string]any{
					"entity":    "/clearLedger/inventoryLedger",
					"operation": "insert",
					"fields": map[string]any{
						"ledgerNo":      fmt.Sprintf("LED-%s-RTD-%d", seqBase, i+1),
						"warehouseId":   map[string]any{"id": warehouseID},
						"skuId":         map[string]any{"id": skuID},
						"binCode":       "DEFAULT",
						"bucket":        "defective",
						"deltaQty":      qty,
						"balanceBefore": before,
						"balanceAfter":  before + qty,
						"refType":       "after_sales_return",
						"refCode":       seqBase,
						"unitCostCents": costSnap,
						"bizDate":       bizDate,
					},
				})
			} else {
				agg.addGood += qty
				before, _ := toInt64Val(bal["onHandGood"])
				mutations = append(mutations, map[string]any{
					"entity":    "/clearLedger/inventoryLedger",
					"operation": "insert",
					"fields": map[string]any{
						"ledgerNo":      fmt.Sprintf("LED-%s-RTG-%d", seqBase, i+1),
						"warehouseId":   map[string]any{"id": warehouseID},
						"skuId":         map[string]any{"id": skuID},
						"binCode":       "DEFAULT",
						"bucket":        "on_hand_good",
						"deltaQty":      qty,
						"balanceBefore": before,
						"balanceAfter":  before + qty,
						"refType":       "after_sales_return",
						"refCode":       seqBase,
						"unitCostCents": costSnap,
						"bizDate":       bizDate,
					},
				})
			}
		} else if dir == "exchange_out" {
			if asType != "exchange" {
				return failBusiness(output, "ERR_INVALID_INPUT", "非换货单不允许包含 exchange_out 行", map[string]any{"afterSalesType": asType})
			}
			exchangeOutTotal += unitRef * qty
			agg := ensureAgg(skuID)
			agg.addReserve += qty
			beforeRes, _ := toInt64Val(bal["reservedQty"])
			avgCost, _ := toInt64Val(bal["movingAvgCostCents"])
			mutations = append(mutations, map[string]any{
				"entity":    "/clearLedger/inventoryLedger",
				"operation": "insert",
				"fields": map[string]any{
					"ledgerNo":      fmt.Sprintf("LED-%s-EXO-%d", seqBase, i+1),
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
		}
	}

	for _, originID := range slOrder {
		origin := salesLineByID[originID]
		returnedQty, _ := toInt64Val(origin["returnedQty"])
		mutations = append(mutations, map[string]any{
			"entity":          "/clearLedger/salesLine",
			"operation":       "update",
			"id":              originID,
			"expectedVersion": toStringVal(origin["version"]),
			"fields": map[string]any{
				"returnedQty": returnedQty + retBySalesLine[originID],
			},
		})
	}

	for _, skuID := range skuOrder {
		bal := balBySKU[skuID]
		agg := aggBySKU[skuID]
		onHand, _ := toInt64Val(bal["onHandGood"])
		reserved, _ := toInt64Val(bal["reservedQty"])
		pendingShip, _ := toInt64Val(bal["pendingShipQty"])
		defective, _ := toInt64Val(bal["defectiveQty"])

		newOnHand := onHand + agg.addGood
		newRes := reserved + agg.addReserve
		if agg.addReserve > 0 && !allowNegative && newRes > newOnHand {
			return failBusiness(output, "ERR_NEGATIVE_STOCK_BLOCKED", fmt.Sprintf("换出 SKU %s 可用库存不足", skuID), map[string]any{"skuId": skuID, "onHandGood": newOnHand, "reservedQty": newRes})
		}
		newPending := pendingShip + agg.addReserve
		newAvail := maxInt64(0, newOnHand-newRes)
		newDebt := maxInt64(0, newRes-newOnHand)
		mutations = append(mutations, map[string]any{
			"entity":          "/clearLedger/inventoryBalance",
			"operation":       "update",
			"id":              extractRefID(bal["id"]),
			"expectedVersion": toStringVal(bal["version"]),
			"fields": map[string]any{
				"onHandGood":      newOnHand,
				"reservedQty":     newRes,
				"pendingShipQty":  newPending,
				"availableQty":    newAvail,
				"negativeDebtQty": newDebt,
				"defectiveQty":    defective + agg.addDefect,
				"status":          balanceStatus(newOnHand, newRes, newDebt),
			},
		})
	}

	// Invariant #5: Same-price exchange produces internal offset = returnTotal and refundDue = 0 (zero cash inflation).
	internalOffset := minInt64(returnTotal, exchangeOutTotal)
	refundDue := maxInt64(0, returnTotal-internalOffset)
	// Primary record state transition (requested/awaiting_return -> inspected) runs BEFORE block mutations on live platform, bumping version N -> N+1.
	asExpVer := toStringVal(record["version"])
	if curVer, vErr := toInt64Val(record["version"]); vErr == nil && curVer > 0 {
		asExpVer = fmt.Sprintf("%d", curVer+1)
	}
	mutations = append(mutations, map[string]any{
		"entity":          "/clearLedger/afterSalesOrder",
		"operation":       "update",
		"id":              asID,
		"expectedVersion": asExpVer,
		"fields": map[string]any{
			"internalOffsetCents": internalOffset,
			"refundDueCents":      refundDue,
		},
	})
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
		"asNo":                seqBase,
		"afterSalesType":      asType,
		"inventoryMutated":    true,
		"returnTotalCents":    returnTotal,
		"exchangeOutCents":    exchangeOutTotal,
		"internalOffsetCents": internalOffset,
		"refundDueCents":      refundDue,
	}
	return nil
}
