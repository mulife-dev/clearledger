package block

import (
	"context"
	"encoding/json"
	"fmt"

	"github.com/muidea/magicBase/internal/modules/blocks/interpreter/pkg/helper"
)

func Handle(ctx context.Context, input map[string]any, output map[string]any) error {
	if err := ctx.Err(); err != nil {
		return err
	}
	if toStringVal(input["action"]) != "dispatch" {
		output["mutations"] = []map[string]any{}
		return nil
	}
	record, ok := input["record"].(map[string]any)
	if !ok {
		return failBusiness(output, "ERR_INVALID_INPUT", "缺少包裹出库单记录", nil)
	}
	shipmentID := extractRefID(record["id"])
	shipmentNo := toStringVal(record["shipmentNo"])
	storeID := extractRefID(record["storeId"])
	warehouseID := extractRefID(record["warehouseId"])
	bizDate := toStringVal(record["bizDate"])
	if shipmentID == "" || storeID == "" || warehouseID == "" {
		return failBusiness(output, "ERR_INVALID_INPUT", "包裹出库单缺少主键或仓店关联", nil)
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

	allItems, _, err := helper.FilterEntityValue(ctx, map[string]any{
		"_entityName":    "shipmentItem",
		"_entityPkgPath": "/clearLedger",
		"params":         map[string]any{"shipmentId": shipmentID},
		"pagination":     map[string]any{"pageNum": 1, "pageSize": 200},
	})
	if err != nil {
		return err
	}
	items := make([]map[string]any, 0, len(allItems))
	slIDs := make([]string, 0, len(allItems))
	slSeen := map[string]bool{}
	for _, it := range allItems {
		if extractRefID(it["shipmentId"]) == shipmentID {
			items = append(items, it)
			slIDs = appendUnique(slIDs, slSeen, extractRefID(it["salesLineId"]))
		}
	}
	if len(items) == 0 {
		return failBusiness(output, "ERR_INVALID_INPUT", "包裹不含内件明细", map[string]any{"shipmentId": shipmentID})
	}
	if len(items) > 50 {
		return failBusiness(output, "ERR_BATCH_LIMIT_EXCEEDED", fmt.Sprintf("单批出库内件超过 50 行上限（当前 %d 行）", len(items)), map[string]any{"lineCount": len(items), "limit": 50})
	}

	warehouseRow := map[string]any{}
	if err := helper.QueryEntityValue(ctx, map[string]any{
		"_entityName":    "warehouse",
		"_entityPkgPath": "/clearLedger",
		"id":             warehouseID,
	}, warehouseRow); err != nil {
		return err
	}

	lineByID := map[string]map[string]any{}
	skuIDs := make([]string, 0, len(slIDs))
	skuSeen := map[string]bool{}
	soIDs := make([]string, 0, len(slIDs))
	soSeen := map[string]bool{}
	if len(slIDs) > 0 {
		fetchedLines, _, err := helper.FilterEntityValue(ctx, map[string]any{
			"_entityName":    "salesLine",
			"_entityPkgPath": "/clearLedger",
			"in":             map[string]any{"id": slIDs},
			"pagination":     map[string]any{"pageNum": 1, "pageSize": 200},
		})
		if err != nil {
			return err
		}
		for _, sl := range fetchedLines {
			id := extractRefID(sl["id"])
			lineByID[id] = sl
			skuIDs = appendUnique(skuIDs, skuSeen, extractRefID(sl["skuId"]))
			soIDs = appendUnique(soIDs, soSeen, extractRefID(sl["salesOrderId"]))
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

	orderByID := map[string]map[string]any{}
	linesBySO := map[string][]map[string]any{}
	if len(soIDs) > 0 {
		allOrders, _, err := helper.FilterEntityValue(ctx, map[string]any{
			"_entityName":    "salesOrder",
			"_entityPkgPath": "/clearLedger",
			"in":             map[string]any{"id": soIDs},
			"pagination":     map[string]any{"pageNum": 1, "pageSize": 200},
		})
		if err != nil {
			return err
		}
		for _, so := range allOrders {
			orderByID[extractRefID(so["id"])] = so
		}

		// Query ALL sibling salesLines of touched orders so split-pack allDone checks stay exact.
		siblingLines, _, err := helper.FilterEntityValue(ctx, map[string]any{
			"_entityName":    "salesLine",
			"_entityPkgPath": "/clearLedger",
			"in":             map[string]any{"salesOrderId": soIDs},
			"pagination":     map[string]any{"pageNum": 1, "pageSize": 200},
		})
		if err != nil {
			return err
		}
		for _, sl := range siblingLines {
			soID := extractRefID(sl["salesOrderId"])
			linesBySO[soID] = append(linesBySO[soID], sl)
		}
	}

	// Aggregate dispatch qty per salesLine and per SKU.
	dispatchByLine := map[string]int64{}
	lineOrder := make([]string, 0)
	dispatchBySKU := map[string]int64{}
	skuOrder := make([]string, 0)
	touchedSO := map[string]bool{}
	soOrder := make([]string, 0)
	snapshotLines := make([]map[string]any, 0, len(items))
	var totalDispatched int64

	for i, it := range items {
		slID := extractRefID(it["salesLineId"])
		sl, ok := lineByID[slID]
		if !ok {
			return failBusiness(output, "ERR_INVALID_INPUT", fmt.Sprintf("第 %d 行引用的销售明细 %s 不存在", i+1, slID), map[string]any{"lineIndex": i + 1, "salesLineId": slID})
		}
		qty, err := toInt64Val(it["qty"])
		if err != nil || qty <= 0 {
			return failBusiness(output, "ERR_INVALID_INPUT", fmt.Sprintf("第 %d 行发货数量必须为正整数", i+1), map[string]any{"lineIndex": i + 1})
		}
		skuID := extractRefID(sl["skuId"])
		if _, ok := balBySKU[skuID]; !ok {
			return failBusiness(output, "ERR_NEGATIVE_STOCK_BLOCKED", fmt.Sprintf("SKU %s 缺少库存余额记录", skuID), map[string]any{"skuId": skuID})
		}
		if _, exists := dispatchByLine[slID]; !exists {
			lineOrder = append(lineOrder, slID)
		}
		dispatchByLine[slID] += qty
		if _, exists := dispatchBySKU[skuID]; !exists {
			skuOrder = append(skuOrder, skuID)
		}
		dispatchBySKU[skuID] += qty
		soID := extractRefID(sl["salesOrderId"])
		if !touchedSO[soID] {
			touchedSO[soID] = true
			soOrder = append(soOrder, soID)
		}
		totalDispatched += qty
		snapshotLines = append(snapshotLines, map[string]any{
			"salesOrderId": soID,
			"salesLineId":  slID,
			"skuId":        skuID,
			"qty":          qty,
		})
	}

	// Validate no overshipment on any sales line.
	for _, slID := range lineOrder {
		sl := lineByID[slID]
		qty, _ := toInt64Val(sl["qty"])
		shipped, _ := toInt64Val(sl["shippedQty"])
		cancelled, _ := toInt64Val(sl["cancelledQty"])
		add := dispatchByLine[slID]
		if shipped+add > qty-cancelled {
			return failBusiness(output, "ERR_OVER_ALLOCATION", fmt.Sprintf("销售明细 %s 累计发货 %d 超过有效应发 %d", slID, shipped+add, qty-cancelled), map[string]any{"salesLineId": slID, "shippedTotal": shipped + add, "maxQty": qty - cancelled})
		}
	}

	// Validate physical on-hand stock sufficiency.
	for _, skuID := range skuOrder {
		bal := balBySKU[skuID]
		onHand, _ := toInt64Val(bal["onHandGood"])
		if onHand < dispatchBySKU[skuID] {
			return failBusiness(output, "ERR_NEGATIVE_STOCK_BLOCKED", fmt.Sprintf("SKU %s 实存正品 %d 不足以出库 %d", skuID, onHand, dispatchBySKU[skuID]), map[string]any{"skuId": skuID, "onHandGood": onHand, "requiredQty": dispatchBySKU[skuID]})
		}
	}

	seqBase := shipmentNo
	if seqBase == "" {
		seqBase = shipmentID
	}
	mutations := make([]map[string]any, 0, len(lineOrder)+len(skuOrder)*2+len(soOrder)+2)

	for _, slID := range lineOrder {
		sl := lineByID[slID]
		shipped, _ := toInt64Val(sl["shippedQty"])
		mutations = append(mutations, map[string]any{
			"entity":          "/clearLedger/salesLine",
			"operation":       "update",
			"id":              slID,
			"expectedVersion": toStringVal(sl["version"]),
			"fields": map[string]any{
				"shippedQty": shipped + dispatchByLine[slID],
			},
		})
	}

	for i, skuID := range skuOrder {
		bal := balBySKU[skuID]
		onHand, _ := toInt64Val(bal["onHandGood"])
		reserved, _ := toInt64Val(bal["reservedQty"])
		pendingShip, _ := toInt64Val(bal["pendingShipQty"])
		avgCost, _ := toInt64Val(bal["movingAvgCostCents"])
		deduct := dispatchBySKU[skuID]

		newOnHand := onHand - deduct
		newRes := maxInt64(0, reserved-deduct)
		newPending := maxInt64(0, pendingShip-deduct)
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
				"status":          balanceStatus(newOnHand, newRes, newDebt),
			},
		})
		mutations = append(mutations, map[string]any{
			"entity":    "/clearLedger/inventoryLedger",
			"operation": "insert",
			"fields": map[string]any{
				"ledgerNo":      fmt.Sprintf("LED-%s-OUT-%d", seqBase, i+1),
				"warehouseId":   map[string]any{"id": warehouseID},
				"skuId":         map[string]any{"id": skuID},
				"binCode":       "DEFAULT",
				"bucket":        "on_hand_good",
				"deltaQty":      -deduct,
				"balanceBefore": onHand,
				"balanceAfter":  newOnHand,
				"refType":       "sales_dispatch",
				"refCode":       seqBase,
				"unitCostCents": avgCost,
				"bizDate":       bizDate,
			},
		})
	}

	// Recompute each affected salesOrder fulfillment status (supports split-pack & merge-pack).
	for _, soID := range soOrder {
		so, ok := orderByID[soID]
		if !ok {
			continue
		}
		allDone := true
		for _, sl := range linesBySO[soID] {
			slID := extractRefID(sl["id"])
			qty, _ := toInt64Val(sl["qty"])
			shipped, _ := toInt64Val(sl["shippedQty"])
			cancelled, _ := toInt64Val(sl["cancelledQty"])
			if shipped+dispatchByLine[slID]+cancelled < qty {
				allDone = false
				break
			}
		}
		nextAction := "mark-partial-shipped"
		nextStatus := "partial_shipped"
		if allDone {
			nextAction = "mark-shipped"
			nextStatus = "shipped"
		}
		if toStringVal(so["status"]) != nextStatus {
			mutations = append(mutations, map[string]any{
				"entity":          "/clearLedger/salesOrder",
				"operation":       "action",
				"action":          nextAction,
				"id":              soID,
				"expectedVersion": toStringVal(so["version"]),
			})
		}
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

	// Atomically issue immutable print snapshot (reprints NEVER deduct inventory again).
	snapshotNo := "PRT-" + seqBase
	payloadBytes, err := json.Marshal(map[string]any{
		"shipmentNo":    seqBase,
		"carrier":       toStringVal(record["carrier"]),
		"trackingNo":    toStringVal(record["trackingNo"]),
		"dispatchedQty": totalDispatched,
		"items":         snapshotLines,
	})
	if err != nil {
		return err
	}
	mutations = append(mutations, map[string]any{
		"entity":    "/clearLedger/printSnapshot",
		"operation": "insert",
		"fields": map[string]any{
			"snapshotNo":   snapshotNo,
			"refType":      "shipment",
			"refCode":      seqBase,
			"templateType": "shipping_label",
			"payloadText":  string(payloadBytes),
		},
	})

	output["mutations"] = mutations
	output["result"] = map[string]any{
		"shipmentNo":    seqBase,
		"snapshotNo":    snapshotNo,
		"dispatchedQty": totalDispatched,
		"ordersTouched": len(soOrder),
	}
	return nil
}
