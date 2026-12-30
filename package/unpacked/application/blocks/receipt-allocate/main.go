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
	if action != "allocate" && action != "close-batch" {
		output["mutations"] = []map[string]any{}
		return nil
	}
	record, ok := input["record"].(map[string]any)
	if !ok {
		return failBusiness(output, "ERR_INVALID_INPUT", "缺少收货批次记录", nil)
	}
	if status := toStringVal(record["status"]); status == "closed" {
		return failBusiness(output, "ERR_INVALID_STATE", "收货批次已结批，禁止继续分款", map[string]any{"status": status})
	}
	batchID := extractRefID(record["id"])
	batchNo := toStringVal(record["batchNo"])
	storeID := extractRefID(record["storeId"])
	warehouseID := extractRefID(record["warehouseId"])
	bizDate := toStringVal(record["bizDate"])
	arrivedQty, err := toInt64Val(record["actualArrivedQty"])
	if err != nil || arrivedQty <= 0 {
		return failBusiness(output, "ERR_INVALID_INPUT", "actualArrivedQty 必须为正整数", nil)
	}
	if batchID == "" || storeID == "" || warehouseID == "" {
		return failBusiness(output, "ERR_INVALID_INPUT", "收货批次缺少主键或仓店关联", nil)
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

	allAllocs, _, err := helper.FilterEntityValue(ctx, map[string]any{
		"_entityName":    "receiptAllocation",
		"_entityPkgPath": "/clearLedger",
		"params":         map[string]any{"receiptBatchId": batchID},
		"pagination":     map[string]any{"pageNum": 1, "pageSize": 200},
	})
	if err != nil {
		return err
	}
	allocs := make([]map[string]any, 0, len(allAllocs))
	skuIDs := make([]string, 0, len(allAllocs))
	skuSeen := map[string]bool{}
	for _, a := range allAllocs {
		if extractRefID(a["receiptBatchId"]) == batchID {
			allocs = append(allocs, a)
			skuIDs = appendUnique(skuIDs, skuSeen, extractRefID(a["skuId"]))
		}
	}
	if len(allocs) == 0 {
		return failBusiness(output, "ERR_INVALID_INPUT", "收货批次不含分款明细", map[string]any{"receiptBatchId": batchID})
	}
	if len(allocs) > 50 {
		return failBusiness(output, "ERR_BATCH_LIMIT_EXCEEDED", fmt.Sprintf("单批分款明细超过 50 行上限（当前 %d 行）", len(allocs)), map[string]any{"lineCount": len(allocs), "limit": 50})
	}

	// Invariant #2: SUM(arrived statuses, excluding shortage) == actualArrivedQty.
	var arrivedSum int64
	var pendingCount int
	for _, a := range allocs {
		status := toStringVal(a["allocStatus"])
		qty, err := toInt64Val(a["qty"])
		if err != nil || qty <= 0 {
			return failBusiness(output, "ERR_INVALID_INPUT", "分款数量必须为正整数", nil)
		}
		if isArrivedStatus(status) {
			arrivedSum += qty
		}
		if status == "unclassified" || status == "style_only_pending_size" {
			pendingCount++
		}
	}
	if arrivedSum != arrivedQty {
		return failBusiness(output, "ERR_OVER_ALLOCATION", fmt.Sprintf("实到分款合计 %d 与 actualArrivedQty %d 不守恒（shortage 不计入实到）", arrivedSum, arrivedQty), map[string]any{"allocatedSum": arrivedSum, "arrivedQty": arrivedQty})
	}
	if action == "close-batch" && pendingCount > 0 {
		return failBusiness(output, "ERR_INVALID_STATE", fmt.Sprintf("仍有 %d 条待分款/待补码记录，禁止结批", pendingCount), map[string]any{"pendingCount": pendingCount})
	}

	warehouseRow := map[string]any{}
	if err := helper.QueryEntityValue(ctx, map[string]any{
		"_entityName":    "warehouse",
		"_entityPkgPath": "/clearLedger",
		"id":             warehouseID,
	}, warehouseRow); err != nil {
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

	type balAgg struct {
		existing    map[string]any
		skuID       string
		addGood     int64
		addDefect   int64
		goodCostSum int64
		allGoodCost bool
	}
	aggOrder := make([]string, 0)
	aggMap := map[string]*balAgg{}
	mutations := make([]map[string]any, 0, len(allocs)*3+1)
	seqBase := batchNo
	if seqBase == "" {
		seqBase = batchID
	}
	appliedCount := 0

	for i, a := range allocs {
		if toBoolVal(a["stockedApplied"]) {
			continue
		}
		status := toStringVal(a["allocStatus"])
		if status != "good_stocked" && status != "defective" {
			continue
		}
		skuID := extractRefID(a["skuId"])
		if skuID == "" {
			return failBusiness(output, "ERR_INVALID_INPUT", fmt.Sprintf("第 %d 行已分款入库/残次必须指定 SKU", i+1), map[string]any{"lineIndex": i + 1})
		}
		qty, _ := toInt64Val(a["qty"])
		costCents, hasCost, err := toOptInt64(a["unitCostCents"])
		if err != nil || (hasCost && costCents < 0) {
			return failBusiness(output, "ERR_INVALID_INPUT", fmt.Sprintf("第 %d 行单位成本非法", i+1), map[string]any{"lineIndex": i + 1})
		}

		agg, exists := aggMap[skuID]
		if !exists {
			agg = &balAgg{
				existing:    balBySKU[skuID],
				skuID:       skuID,
				allGoodCost: true,
			}
			aggMap[skuID] = agg
			aggOrder = append(aggOrder, skuID)
		}

		unitCostOut := int64(0)
		if hasCost {
			unitCostOut = costCents
		}
		if status == "good_stocked" {
			agg.addGood += qty
			if hasCost {
				agg.goodCostSum += qty * costCents
			} else {
				agg.allGoodCost = false
			}
			before := int64(0)
			if agg.existing != nil {
				before, _ = toInt64Val(agg.existing["onHandGood"])
			}
			mutations = append(mutations, map[string]any{
				"entity":    "/clearLedger/inventoryLedger",
				"operation": "insert",
				"fields": map[string]any{
					"ledgerNo":      fmt.Sprintf("LED-%s-RC-%d", seqBase, i+1),
					"warehouseId":   map[string]any{"id": warehouseID},
					"skuId":         map[string]any{"id": skuID},
					"binCode":       "DEFAULT",
					"bucket":        "on_hand_good",
					"deltaQty":      qty,
					"balanceBefore": before,
					"balanceAfter":  before + qty,
					"refType":       "purchase_receipt",
					"refCode":       seqBase,
					"unitCostCents": unitCostOut,
					"bizDate":       bizDate,
				},
			})
			costStatus := "pending"
			if hasCost {
				costStatus = "confirmed"
			}
			mutations = append(mutations, map[string]any{
				"entity":    "/clearLedger/skuCostLedger",
				"operation": "insert",
				"fields": map[string]any{
					"entryNo":              fmt.Sprintf("COST-%s-%d", seqBase, i+1),
					"warehouseId":          map[string]any{"id": warehouseID},
					"skuId":                map[string]any{"id": skuID},
					"costStatus":           costStatus,
					"unitCostCents":        unitCostOut,
					"movingAvgCostCents":   unitCostOut,
					"adjustmentDeltaCents": int64(0),
					"refCode":              seqBase,
					"bizDate":              bizDate,
				},
			})
		} else {
			agg.addDefect += qty
			before := int64(0)
			if agg.existing != nil {
				before, _ = toInt64Val(agg.existing["defectiveQty"])
			}
			mutations = append(mutations, map[string]any{
				"entity":    "/clearLedger/inventoryLedger",
				"operation": "insert",
				"fields": map[string]any{
					"ledgerNo":      fmt.Sprintf("LED-%s-DF-%d", seqBase, i+1),
					"warehouseId":   map[string]any{"id": warehouseID},
					"skuId":         map[string]any{"id": skuID},
					"binCode":       "DEFAULT",
					"bucket":        "defective",
					"deltaQty":      qty,
					"balanceBefore": before,
					"balanceAfter":  before + qty,
					"refType":       "purchase_receipt",
					"refCode":       seqBase,
					"unitCostCents": unitCostOut,
					"bizDate":       bizDate,
				},
			})
		}

		mutations = append(mutations, map[string]any{
			"entity":          "/clearLedger/receiptAllocation",
			"operation":       "update",
			"id":              extractRefID(a["id"]),
			"expectedVersion": toStringVal(a["version"]),
			"fields": map[string]any{
				"stockedApplied": true,
			},
		})
		appliedCount++
	}

	for _, skuID := range aggOrder {
		agg := aggMap[skuID]
		if agg.existing != nil {
			onHand, _ := toInt64Val(agg.existing["onHandGood"])
			reserved, _ := toInt64Val(agg.existing["reservedQty"])
			inTransit, _ := toInt64Val(agg.existing["purchaseInTransit"])
			defective, _ := toInt64Val(agg.existing["defectiveQty"])
			avgCost, _ := toInt64Val(agg.existing["movingAvgCostCents"])
			costStatus := toStringVal(agg.existing["costStatus"])
			if costStatus == "" {
				costStatus = "pending"
			}
			newOnHand := onHand + agg.addGood
			newAvail := maxInt64(0, newOnHand-reserved)
			newDebt := maxInt64(0, reserved-newOnHand)
			newInTransit := maxInt64(0, inTransit-agg.addGood)
			newDefect := defective + agg.addDefect
			newAvg := avgCost
			if agg.addGood > 0 {
				if agg.allGoodCost && newOnHand > 0 {
					newAvg = roundHalfUpDiv(onHand*avgCost+agg.goodCostSum, newOnHand)
					costStatus = "confirmed"
				} else {
					costStatus = "pending"
				}
			}
			mutations = append(mutations, map[string]any{
				"entity":          "/clearLedger/inventoryBalance",
				"operation":       "update",
				"id":              extractRefID(agg.existing["id"]),
				"expectedVersion": toStringVal(agg.existing["version"]),
				"fields": map[string]any{
					"onHandGood":         newOnHand,
					"availableQty":       newAvail,
					"negativeDebtQty":    newDebt,
					"purchaseInTransit":  newInTransit,
					"defectiveQty":       newDefect,
					"movingAvgCostCents": newAvg,
					"costStatus":         costStatus,
					"status":             balanceStatus(newOnHand, reserved, newDebt),
				},
			})
		} else {
			newAvg := int64(0)
			costStatus := "pending"
			if agg.addGood > 0 && agg.allGoodCost {
				newAvg = roundHalfUpDiv(agg.goodCostSum, agg.addGood)
				costStatus = "confirmed"
			}
			mutations = append(mutations, map[string]any{
				"entity":    "/clearLedger/inventoryBalance",
				"operation": "insert",
				"fields": map[string]any{
					"balanceKey":           fmt.Sprintf("%s|%s|DEFAULT", warehouseID, skuID),
					"warehouseId":          map[string]any{"id": warehouseID},
					"skuId":                map[string]any{"id": skuID},
					"binCode":              "DEFAULT",
					"onHandGood":           agg.addGood,
					"reservedQty":          int64(0),
					"availableQty":         agg.addGood,
					"pendingShipQty":       int64(0),
					"purchaseInTransit":    int64(0),
					"transferInTransit":    int64(0),
					"returnPendingInspect": int64(0),
					"defectiveQty":         agg.addDefect,
					"borrowedInQty":        int64(0),
					"lentOutQty":           int64(0),
					"negativeDebtQty":      int64(0),
					"movingAvgCostCents":   newAvg,
					"costStatus":           costStatus,
					"status":               "normal",
				},
			})
		}
	}

	if appliedCount > 0 {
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
		"batchNo":      seqBase,
		"arrivedQty":   arrivedQty,
		"allocatedSum": arrivedSum,
		"appliedLines": appliedCount,
	}
	return nil
}
