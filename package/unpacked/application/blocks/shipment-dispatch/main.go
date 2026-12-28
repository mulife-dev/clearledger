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
		return fmt.Errorf("ERR_INVALID_INPUT: 缺少包裹出库单记录")
	}
	shipmentID := extractRefID(record["id"])
	shipmentNo := toStringVal(record["shipmentNo"])
	storeID := extractRefID(record["storeId"])
	warehouseID := extractRefID(record["warehouseId"])
	bizDate := toStringVal(record["bizDate"])
	if shipmentID == "" || storeID == "" || warehouseID == "" {
		return fmt.Errorf("ERR_INVALID_INPUT: 包裹出库单缺少主键或仓店关联")
	}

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

	// MP-02 upgrade hook: pass params filter for shipmentId
	allItems, _, err := helper.FilterEntityValue(ctx, map[string]any{
		"_entityName":    "shipmentItem",
		"_entityPkgPath": "/clearLedger",
		"_pageNum":       1,
		"_pageSize":      100,
	})
	if err != nil {
		return err
	}
	items := make([]map[string]any, 0)
	for _, it := range allItems {
		if extractRefID(it["shipmentId"]) == shipmentID {
			items = append(items, it)
		}
	}
	if len(items) == 0 {
		return fmt.Errorf("ERR_INVALID_INPUT: 包裹不含内件明细")
	}
	if len(items) > 15 {
		return fmt.Errorf("ERR_BATCH_LIMIT_EXCEEDED: 单批出库内件超过 15 行上限（当前 %d 行）", len(items))
	}

	warehouseRow := map[string]any{}
	if err := helper.QueryEntityValue(ctx, map[string]any{
		"_entityName":    "warehouse",
		"_entityPkgPath": "/clearLedger",
		"id":             warehouseID,
	}, warehouseRow); err != nil {
		return err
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
	balBySKU := map[string]map[string]any{}
	for _, b := range allBalances {
		if extractRefID(b["warehouseId"]) == warehouseID && toStringVal(b["binCode"]) == "DEFAULT" {
			balBySKU[extractRefID(b["skuId"])] = b
		}
	}

	// MP-02 upgrade hook: pass params filter for salesLine IDs IN (...)
	allSalesLines, _, err := helper.FilterEntityValue(ctx, map[string]any{
		"_entityName":    "salesLine",
		"_entityPkgPath": "/clearLedger",
		"_pageNum":       1,
		"_pageSize":      100,
	})
	if err != nil {
		return err
	}
	lineByID := map[string]map[string]any{}
	linesBySO := map[string][]map[string]any{}
	for _, sl := range allSalesLines {
		id := extractRefID(sl["id"])
		lineByID[id] = sl
		soID := extractRefID(sl["salesOrderId"])
		linesBySO[soID] = append(linesBySO[soID], sl)
	}

	// MP-02 upgrade hook: pass params filter for touched salesOrder IDs IN (...)
	allOrders, _, err := helper.FilterEntityValue(ctx, map[string]any{
		"_entityName":    "salesOrder",
		"_entityPkgPath": "/clearLedger",
		"_pageNum":       1,
		"_pageSize":      100,
	})
	if err != nil {
		return err
	}
	orderByID := map[string]map[string]any{}
	for _, so := range allOrders {
		orderByID[extractRefID(so["id"])] = so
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
			return fmt.Errorf("ERR_INVALID_INPUT: 第 %d 行引用的销售明细 %s 不存在", i+1, slID)
		}
		qty, err := toInt64Val(it["qty"])
		if err != nil || qty <= 0 {
			return fmt.Errorf("ERR_INVALID_INPUT: 第 %d 行发货数量必须为正整数", i+1)
		}
		skuID := extractRefID(sl["skuId"])
		if _, ok := balBySKU[skuID]; !ok {
			return fmt.Errorf("ERR_NEGATIVE_STOCK_BLOCKED: SKU %s 缺少库存余额记录", skuID)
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
			return fmt.Errorf("ERR_OVER_ALLOCATION: 销售明细 %s 累计发货 %d 超过有效应发 %d", slID, shipped+add, qty-cancelled)
		}
	}

	// Validate physical on-hand stock sufficiency.
	for _, skuID := range skuOrder {
		bal := balBySKU[skuID]
		onHand, _ := toInt64Val(bal["onHandGood"])
		if onHand < dispatchBySKU[skuID] {
			return fmt.Errorf("ERR_NEGATIVE_STOCK_BLOCKED: SKU %s 实存正品 %d 不足以出库 %d", skuID, onHand, dispatchBySKU[skuID])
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
