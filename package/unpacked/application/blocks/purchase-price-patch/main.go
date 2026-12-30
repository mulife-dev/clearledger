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
		return failBusiness(output, "ERR_INVALID_INPUT", "缺少采购明细行记录", nil)
	}
	params, ok := input["input"].(map[string]any)
	if !ok {
		return failBusiness(output, "ERR_INVALID_INPUT", "缺少补价输入参数", nil)
	}
	lineID := extractRefID(record["id"])
	poID := extractRefID(record["purchaseOrderId"])
	skuID := extractRefID(record["skuId"])
	if lineID == "" || poID == "" {
		return failBusiness(output, "ERR_INVALID_INPUT", "采购明细缺少主键或所属采购单", nil)
	}
	newPrice, err := toInt64Val(params["unitPriceCents"])
	if err != nil || newPrice <= 0 {
		return failBusiness(output, "ERR_INVALID_INPUT", "补录进价必须大于 0", nil)
	}
	bizDate := toStringVal(params["bizDate"])
	if bizDate == "" {
		return failBusiness(output, "ERR_INVALID_INPUT", "缺少业务日期 bizDate", nil)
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

	periods, _, err := helper.FilterEntityValue(ctx, map[string]any{
		"_entityName":    "accountingPeriod",
		"_entityPkgPath": "/clearLedger",
		"params":         map[string]any{"storeId": storeID},
		"pagination":     map[string]any{"pageNum": 1, "pageSize": 100},
	})
	if err != nil {
		return err
	}
	if code, msg := isPeriodLocked(periods, storeID, bizDate); code != "" {
		return failBusiness(output, code, msg, map[string]any{"storeId": storeID, "bizDate": bizDate})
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
		allBalances, _, err := helper.FilterEntityValue(ctx, map[string]any{
			"_entityName":    "inventoryBalance",
			"_entityPkgPath": "/clearLedger",
			"params":         map[string]any{"warehouseId": warehouseID, "skuId": skuID, "binCode": "DEFAULT"},
			"pagination":     map[string]any{"pageNum": 1, "pageSize": 100},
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
