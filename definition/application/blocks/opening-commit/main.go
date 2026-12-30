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
	if action != "commit" {
		output["mutations"] = []map[string]any{}
		return nil
	}
	record, ok := input["record"].(map[string]any)
	if !ok {
		return failBusiness(output, "ERR_INVALID_INPUT", "缺少期初建账批次记录", nil)
	}
	batchID := extractRefID(record["id"])
	batchNo := toStringVal(record["batchNo"])
	storeID := extractRefID(record["storeId"])
	warehouseID := extractRefID(record["warehouseId"])
	bizDate := toStringVal(record["bizDate"])
	if batchID == "" || storeID == "" || warehouseID == "" {
		return failBusiness(output, "ERR_INVALID_INPUT", "期初建账批次缺少主键或仓店关联", nil)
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
		"_entityName":    "openingStockLine",
		"_entityPkgPath": "/clearLedger",
		"params":         map[string]any{"batchId": batchID},
		"pagination":     map[string]any{"pageNum": 1, "pageSize": 200},
	})
	if err != nil {
		return err
	}
	lines := make([]map[string]any, 0, len(allLines))
	skuIDs := make([]string, 0, len(allLines))
	skuSeen := map[string]bool{}
	for _, line := range allLines {
		if extractRefID(line["batchId"]) == batchID {
			lines = append(lines, line)
			skuIDs = appendUnique(skuIDs, skuSeen, extractRefID(line["skuId"]))
		}
	}
	if len(lines) == 0 {
		return failBusiness(output, "ERR_INVALID_INPUT", "期初建账批次不含明细行", map[string]any{"batchId": batchID})
	}
	if len(lines) > 50 {
		return failBusiness(output, "ERR_BATCH_LIMIT_EXCEEDED", fmt.Sprintf("单批期初建账明细超过 50 行上限（当前 %d 行）", len(lines)), map[string]any{"lineCount": len(lines), "limit": 50})
	}

	warehouseRow := map[string]any{}
	if err := helper.QueryEntityValue(ctx, map[string]any{
		"_entityName":    "warehouse",
		"_entityPkgPath": "/clearLedger",
		"id":             warehouseID,
	}, warehouseRow); err != nil {
		return err
	}

	balByKey := map[string]map[string]any{}
	if len(skuIDs) > 0 {
		allBalances, _, err := helper.FilterEntityValue(ctx, map[string]any{
			"_entityName":    "inventoryBalance",
			"_entityPkgPath": "/clearLedger",
			"params":         map[string]any{"warehouseId": warehouseID},
			"in":             map[string]any{"skuId": skuIDs},
			"pagination":     map[string]any{"pageNum": 1, "pageSize": 200},
		})
		if err != nil {
			return err
		}
		for _, b := range allBalances {
			if extractRefID(b["warehouseId"]) != warehouseID {
				continue
			}
			key := extractRefID(b["skuId"]) + "|" + toStringVal(b["binCode"])
			balByKey[key] = b
		}
	}

	mutations := make([]map[string]any, 0, len(lines)*3+1)
	var totalQty int64
	seqBase := batchNo
	if seqBase == "" {
		seqBase = batchID
	}

	// Aggregate updates per balance key so each balance gets at most one mutation.
	type balAgg struct {
		existing    map[string]any
		skuID       string
		binCode     string
		addQty      int64
		addCostSum  int64
		hasAllCosts bool
	}
	aggOrder := make([]string, 0, len(lines))
	aggMap := map[string]*balAgg{}

	for i, line := range lines {
		skuID := extractRefID(line["skuId"])
		binCode := toStringVal(line["binCode"])
		if binCode == "" {
			binCode = "DEFAULT"
		}
		qty, err := toInt64Val(line["qty"])
		if err != nil || qty <= 0 {
			return failBusiness(output, "ERR_INVALID_INPUT", fmt.Sprintf("第 %d 行期初数量必须为正整数", i+1), map[string]any{"lineIndex": i + 1})
		}
		costCents, hasCost, err := toOptInt64(line["unitCostCents"])
		if err != nil || (hasCost && costCents < 0) {
			return failBusiness(output, "ERR_INVALID_INPUT", fmt.Sprintf("第 %d 行期初单位成本非法", i+1), map[string]any{"lineIndex": i + 1})
		}
		if skuID == "" {
			return failBusiness(output, "ERR_INVALID_INPUT", fmt.Sprintf("第 %d 行缺少 SKU", i+1), map[string]any{"lineIndex": i + 1})
		}
		key := skuID + "|" + binCode
		agg, exists := aggMap[key]
		if !exists {
			agg = &balAgg{
				existing:    balByKey[key],
				skuID:       skuID,
				binCode:     binCode,
				hasAllCosts: true,
			}
			aggMap[key] = agg
			aggOrder = append(aggOrder, key)
		}
		agg.addQty += qty
		if hasCost {
			agg.addCostSum += qty * costCents
		} else {
			agg.hasAllCosts = false
		}
		totalQty += qty

		var balBefore int64
		if agg.existing != nil {
			balBefore, _ = toInt64Val(agg.existing["onHandGood"])
		}
		unitCostOut := int64(0)
		if hasCost {
			unitCostOut = costCents
		}
		ledgerFields := map[string]any{
			"ledgerNo":      fmt.Sprintf("LED-%s-OB-%d", seqBase, i+1),
			"warehouseId":   map[string]any{"id": warehouseID},
			"skuId":         map[string]any{"id": skuID},
			"binCode":       binCode,
			"bucket":        "on_hand_good",
			"deltaQty":      qty,
			"balanceBefore": balBefore,
			"balanceAfter":  balBefore + qty,
			"refType":       "opening_balance",
			"refCode":       seqBase,
			"unitCostCents": unitCostOut,
			"bizDate":       bizDate,
		}
		mutations = append(mutations, map[string]any{
			"entity":    "/clearLedger/inventoryLedger",
			"operation": "insert",
			"fields":    ledgerFields,
		})
	}

	for _, key := range aggOrder {
		agg := aggMap[key]
		if agg.existing != nil {
			onHand, _ := toInt64Val(agg.existing["onHandGood"])
			reserved, _ := toInt64Val(agg.existing["reservedQty"])
			avgCost, _ := toInt64Val(agg.existing["movingAvgCostCents"])
			newOnHand := onHand + agg.addQty
			newAvail := maxInt64(0, newOnHand-reserved)
			newDebt := maxInt64(0, reserved-newOnHand)
			newAvg := avgCost
			costStatus := toStringVal(agg.existing["costStatus"])
			if costStatus == "" {
				costStatus = "pending"
			}
			if agg.hasAllCosts && newOnHand > 0 {
				newAvg = roundHalfUpDiv(onHand*avgCost+agg.addCostSum, newOnHand)
				costStatus = "confirmed"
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
					"movingAvgCostCents": newAvg,
					"costStatus":         costStatus,
					"status":             balanceStatus(newOnHand, reserved, newDebt),
				},
			})
		} else {
			newAvg := int64(0)
			costStatus := "pending"
			if agg.hasAllCosts && agg.addQty > 0 {
				newAvg = roundHalfUpDiv(agg.addCostSum, agg.addQty)
				costStatus = "confirmed"
			}
			mutations = append(mutations, map[string]any{
				"entity":    "/clearLedger/inventoryBalance",
				"operation": "insert",
				"fields": map[string]any{
					"balanceKey":           fmt.Sprintf("%s|%s|%s", warehouseID, agg.skuID, agg.binCode),
					"warehouseId":          map[string]any{"id": warehouseID},
					"skuId":                map[string]any{"id": agg.skuID},
					"binCode":              agg.binCode,
					"onHandGood":           agg.addQty,
					"reservedQty":          int64(0),
					"availableQty":         agg.addQty,
					"pendingShipQty":       int64(0),
					"purchaseInTransit":    int64(0),
					"transferInTransit":    int64(0),
					"returnPendingInspect": int64(0),
					"defectiveQty":         int64(0),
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

	// Increment warehouse ledgerSeq (Invariant: stock count concurrency fence).
	mutations = append(mutations, map[string]any{
		"entity":          "/clearLedger/warehouse",
		"operation":       "adjust",
		"id":              warehouseID,
		"expectedVersion": toStringVal(warehouseRow["version"]),
		"adjustments": []map[string]any{
			{"field": "ledgerSeq", "delta": int64(1), "min": int64(0), "max": int64(999999999)},
		},
	})

	// Invariant #6: Opening balance produces ZERO purchase order or supplier AP mutation.
	output["mutations"] = mutations
	output["result"] = map[string]any{
		"batchNo":   seqBase,
		"lineCount": len(lines),
		"totalQty":  totalQty,
	}
	return nil
}
