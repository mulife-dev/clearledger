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
		return fmt.Errorf("ERR_INVALID_INPUT: 缺少采购明细行记录")
	}
	params, ok := input["input"].(map[string]any)
	if !ok {
		return fmt.Errorf("ERR_INVALID_INPUT: 缺少补价输入参数")
	}
	lineID := extractRefID(record["id"])
	poID := extractRefID(record["purchaseOrderId"])
	skuID := extractRefID(record["skuId"])
	if lineID == "" || poID == "" {
		return fmt.Errorf("ERR_INVALID_INPUT: 采购明细缺少主键或所属采购单")
	}
	newPrice, err := toInt64Val(params["unitPriceCents"])
	if err != nil || newPrice <= 0 {
		return fmt.Errorf("ERR_INVALID_INPUT: 补录进价必须大于 0")
	}
	bizDate := toStringVal(params["bizDate"])
	if bizDate == "" {
		return fmt.Errorf("ERR_INVALID_INPUT: 缺少业务日期 bizDate")
	}

	poRow := map[string]any{}
	if err := helper.QueryEntityValue(ctx, map[string]any{
		"_entityName":    "purchaseOrder",
		"_entityPkgPath": "/clearLedger",
		"id":             poID,
	}, poRow); err != nil {
		return err
	}
	storeID := extractRefID(poRow["storeId"])
	warehouseID := extractRefID(poRow["warehouseId"])

	// MP-02 upgrade hook: pass params filter for storeId
	periods, _, err := helper.FilterEntityValue(ctx, map[string]any{
		"_entityName":    "accountingPeriod",
		"_entityPkgPath": "/clearLedger",
		"_pageNum":       1,
		"_pageSize":      100,
	})
	if err != nil {
		return err
	}
	if err := isPeriodLocked(periods, storeID, bizDate); err != nil {
		return err
	}

	orderedQty, _ := toInt64Val(record["orderedQty"])
	receivedQty, _ := toInt64Val(record["receivedQty"])
	oldPrice, hadOldPrice, err := toOptInt64(record["unitPriceCents"])
	if err != nil {
		return err
	}
	if !hadOldPrice {
		oldPrice = 0
	}
	diffPerUnit := newPrice - oldPrice
	qtyForDelta := receivedQty
	if qtyForDelta <= 0 {
		qtyForDelta = orderedQty
	}
	adjDelta := diffPerUnit * qtyForDelta

	mutations := []map[string]any{
		{
			"entity":          "/clearLedger/purchaseLine",
			"operation":       "update",
			"id":              lineID,
			"expectedVersion": toStringVal(record["version"]),
			"fields": map[string]any{
				"unitPriceCents":  newPrice,
				"lineAmountCents": orderedQty * newPrice,
				"costStatus":      "confirmed",
			},
		},
	}

	newAvgCost := newPrice
	if skuID != "" && warehouseID != "" {
		// MP-02 upgrade hook: pass params filter for warehouseId and skuId
		allBalances, _, err := helper.FilterEntityValue(ctx, map[string]any{
			"_entityName":    "inventoryBalance",
			"_entityPkgPath": "/clearLedger",
			"_pageNum":       1,
			"_pageSize":      100,
		})
		if err != nil {
			return err
		}
		var targetBal map[string]any
		for _, b := range allBalances {
			if extractRefID(b["warehouseId"]) == warehouseID && extractRefID(b["skuId"]) == skuID && toStringVal(b["binCode"]) == "DEFAULT" {
				targetBal = b
				break
			}
		}
		if targetBal != nil {
			onHand, _ := toInt64Val(targetBal["onHandGood"])
			curAvg, _ := toInt64Val(targetBal["movingAvgCostCents"])
			if onHand > 0 {
				totalVal := onHand*curAvg + diffPerUnit*receivedQty
				if totalVal < 0 {
					totalVal = 0
				}
				newAvgCost = roundHalfUpDiv(totalVal, onHand)
			}
			mutations = append(mutations, map[string]any{
				"entity":          "/clearLedger/inventoryBalance",
				"operation":       "update",
				"id":              extractRefID(targetBal["id"]),
				"expectedVersion": toStringVal(targetBal["version"]),
				"fields": map[string]any{
					"movingAvgCostCents": newAvgCost,
					"costStatus":         "confirmed",
				},
			})
		}

		// Strategy B: append current-period cost adjustment entry; never mutate historical salesOrder.
		mutations = append(mutations, map[string]any{
			"entity":    "/clearLedger/skuCostLedger",
			"operation": "insert",
			"fields": map[string]any{
				"entryNo":              fmt.Sprintf("COST-PATCH-%s-%s", lineID, bizDate),
				"warehouseId":          map[string]any{"id": warehouseID},
				"skuId":                map[string]any{"id": skuID},
				"costStatus":           "confirmed",
				"unitCostCents":        newPrice,
				"movingAvgCostCents":   newAvgCost,
				"adjustmentDeltaCents": adjDelta,
				"refCode":              toStringVal(poRow["poNo"]),
				"bizDate":              bizDate,
			},
		})
	}

	output["mutations"] = mutations
	output["result"] = map[string]any{
		"strategy":             "B_CURRENT_PERIOD_ADJUSTMENT",
		"purchaseLineId":       lineID,
		"oldUnitPriceCents":    oldPrice,
		"newUnitPriceCents":    newPrice,
		"adjustmentDeltaCents": adjDelta,
		"movingAvgCostCents":   newAvgCost,
	}
	return nil
}
