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
	if action != "confirm" && action != "reverse" {
		output["mutations"] = []map[string]any{}
		return nil
	}
	record, ok := input["record"].(map[string]any)
	if !ok {
		return failBusiness(output, "ERR_INVALID_INPUT", "缺少收付款凭证记录", nil)
	}
	voucherID := extractRefID(record["id"])
	voucherNo := toStringVal(record["voucherNo"])
	storeID := extractRefID(record["storeId"])
	partyID := extractRefID(record["partyId"])
	direction := toStringVal(record["direction"])
	amountCents, err := toInt64Val(record["amountCents"])
	bizDate := toStringVal(record["bizDate"])
	if voucherID == "" || storeID == "" || partyID == "" {
		return failBusiness(output, "ERR_INVALID_INPUT", "凭证缺少主键或门店/往来方关联", nil)
	}
	if err != nil || amountCents < 0 {
		return failBusiness(output, "ERR_INVALID_INPUT", "凭证金额非法", nil)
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

	// Invariant #4: Payment confirm/reverse NEVER reads or mutates inventoryBalance / inventoryLedger.
	allSettlements, _, err := helper.FilterEntityValue(ctx, map[string]any{
		"_entityName":    "arApSettlement",
		"_entityPkgPath": "/clearLedger",
		"params":         map[string]any{"voucherId": voucherID},
		"pagination":     map[string]any{"pageNum": 1, "pageSize": 200},
	})
	if err != nil {
		return err
	}
	rows := make([]map[string]any, 0, len(allSettlements))
	soIDs := make([]string, 0)
	soSeen := map[string]bool{}
	poIDs := make([]string, 0)
	poSeen := map[string]bool{}
	asIDs := make([]string, 0)
	asSeen := map[string]bool{}
	for _, s := range allSettlements {
		if extractRefID(s["voucherId"]) != voucherID {
			continue
		}
		rows = append(rows, s)
		if action == "confirm" && (toBoolVal(s["applied"]) || toBoolVal(s["isReversal"])) {
			continue
		}
		if action == "reverse" && (!toBoolVal(s["applied"]) || toBoolVal(s["isReversal"])) {
			continue
		}
		soIDs = appendUnique(soIDs, soSeen, extractRefID(s["salesOrderId"]))
		poIDs = appendUnique(poIDs, poSeen, extractRefID(s["purchaseOrderId"]))
		asIDs = appendUnique(asIDs, asSeen, extractRefID(s["afterSalesOrderId"]))
	}

	partyRow := map[string]any{}
	if err := helper.QueryEntityValue(ctx, map[string]any{
		"_entityName":    "party",
		"_entityPkgPath": "/clearLedger",
		"id":             partyID,
	}, partyRow); err != nil {
		return err
	}

	soByID := map[string]map[string]any{}
	if len(soIDs) > 0 {
		allSalesOrders, _, err := helper.FilterEntityValue(ctx, map[string]any{
			"_entityName":    "salesOrder",
			"_entityPkgPath": "/clearLedger",
			"in":             map[string]any{"id": soIDs},
			"pagination":     map[string]any{"pageNum": 1, "pageSize": 200},
		})
		if err != nil {
			return err
		}
		for _, r := range allSalesOrders {
			soByID[extractRefID(r["id"])] = r
		}
	}

	poByID := map[string]map[string]any{}
	if len(poIDs) > 0 {
		allPOs, _, err := helper.FilterEntityValue(ctx, map[string]any{
			"_entityName":    "purchaseOrder",
			"_entityPkgPath": "/clearLedger",
			"in":             map[string]any{"id": poIDs},
			"pagination":     map[string]any{"pageNum": 1, "pageSize": 200},
		})
		if err != nil {
			return err
		}
		for _, r := range allPOs {
			poByID[extractRefID(r["id"])] = r
		}
	}

	asByID := map[string]map[string]any{}
	if len(asIDs) > 0 {
		allAS, _, err := helper.FilterEntityValue(ctx, map[string]any{
			"_entityName":    "afterSalesOrder",
			"_entityPkgPath": "/clearLedger",
			"in":             map[string]any{"id": asIDs},
			"pagination":     map[string]any{"pageNum": 1, "pageSize": 200},
		})
		if err != nil {
			return err
		}
		for _, r := range allAS {
			asByID[extractRefID(r["id"])] = r
		}
	}

	seqBase := voucherNo
	if seqBase == "" {
		seqBase = voucherID
	}

	mutations := make([]map[string]any, 0, len(rows)*2+4)
	soDelta := map[string]int64{}
	soOrder := make([]string, 0)
	poDelta := map[string]int64{}
	poOrder := make([]string, 0)
	asDelta := map[string]int64{}
	asOrder := make([]string, 0)
	var arDelta int64
	var apDelta int64
	var totalSettled int64

	if action == "confirm" {
		for i, s := range rows {
			if toBoolVal(s["applied"]) || toBoolVal(s["isReversal"]) {
				continue
			}
			settled, err := toInt64Val(s["settledCents"])
			if err != nil || settled <= 0 {
				return failBusiness(output, "ERR_INVALID_INPUT", fmt.Sprintf("第 %d 行核销金额必须为正整数", i+1), map[string]any{"lineIndex": i + 1})
			}
			totalSettled += settled
			internalOffset := toBoolVal(s["isInternalOffset"])
			targetType := toStringVal(s["targetType"])

			switch targetType {
			case "sales_order":
				id := extractRefID(s["salesOrderId"])
				if _, ok := soByID[id]; !ok {
					return failBusiness(output, "ERR_INVALID_INPUT", fmt.Sprintf("销售单 %s 不存在", id), map[string]any{"salesOrderId": id})
				}
				if _, exists := soDelta[id]; !exists {
					soOrder = append(soOrder, id)
				}
				soDelta[id] += settled
				if !internalOffset {
					arDelta -= settled
				}
			case "purchase_order":
				id := extractRefID(s["purchaseOrderId"])
				if _, ok := poByID[id]; !ok {
					return failBusiness(output, "ERR_INVALID_INPUT", fmt.Sprintf("采购单 %s 不存在", id), map[string]any{"purchaseOrderId": id})
				}
				if _, exists := poDelta[id]; !exists {
					poOrder = append(poOrder, id)
				}
				poDelta[id] += settled
				if !internalOffset {
					apDelta -= settled
				}
			case "after_sales":
				id := extractRefID(s["afterSalesOrderId"])
				if _, ok := asByID[id]; !ok {
					return failBusiness(output, "ERR_INVALID_INPUT", fmt.Sprintf("售后单 %s 不存在", id), map[string]any{"afterSalesOrderId": id})
				}
				if _, exists := asDelta[id]; !exists {
					asOrder = append(asOrder, id)
				}
				asDelta[id] += settled
			case "opening_balance":
				if !internalOffset {
					if direction == "in_receipt" || direction == "refund_in" {
						arDelta -= settled
					} else {
						apDelta -= settled
					}
				}
			default:
				return failBusiness(output, "ERR_INVALID_INPUT", fmt.Sprintf("未知核销目标类型 %s", targetType), map[string]any{"targetType": targetType})
			}

			mutations = append(mutations, map[string]any{
				"entity":          "/clearLedger/arApSettlement",
				"operation":       "update",
				"id":              extractRefID(s["id"]),
				"expectedVersion": toStringVal(s["version"]),
				"fields": map[string]any{
					"applied": true,
				},
			})
		}

		if totalSettled > amountCents {
			return failBusiness(output, "ERR_OVER_ALLOCATION", fmt.Sprintf("核销合计 %d 超过凭证金额 %d", totalSettled, amountCents), map[string]any{"totalSettledCents": totalSettled, "amountCents": amountCents})
		}

		for _, id := range soOrder {
			so := soByID[id]
			gross, _ := toInt64Val(so["grossAmountCents"])
			disc, _ := toInt64Val(so["headerDiscountCents"])
			net := gross - disc
			cur, _ := toInt64Val(so["settledCents"])
			if cur+soDelta[id] > net {
				return failBusiness(output, "ERR_OVER_ALLOCATION", fmt.Sprintf("销售单 %s 累计核销 %d 超过应收净额 %d", id, cur+soDelta[id], net), map[string]any{"salesOrderId": id, "settledTotalCents": cur + soDelta[id], "netCents": net})
			}
			mutations = append(mutations, map[string]any{
				"entity":          "/clearLedger/salesOrder",
				"operation":       "update",
				"id":              id,
				"expectedVersion": toStringVal(so["version"]),
				"fields": map[string]any{
					"settledCents": cur + soDelta[id],
				},
			})
		}
		for _, id := range poOrder {
			po := poByID[id]
			total, _ := toInt64Val(po["totalAmountCents"])
			cur, _ := toInt64Val(po["settledCents"])
			if cur+poDelta[id] > total {
				return failBusiness(output, "ERR_OVER_ALLOCATION", fmt.Sprintf("采购单 %s 累计核销 %d 超过应付总额 %d", id, cur+poDelta[id], total), map[string]any{"purchaseOrderId": id, "settledTotalCents": cur + poDelta[id], "totalCents": total})
			}
			mutations = append(mutations, map[string]any{
				"entity":          "/clearLedger/purchaseOrder",
				"operation":       "update",
				"id":              id,
				"expectedVersion": toStringVal(po["version"]),
				"fields": map[string]any{
					"settledCents": cur + poDelta[id],
				},
			})
		}
		for _, id := range asOrder {
			as := asByID[id]
			due, _ := toInt64Val(as["refundDueCents"])
			paid, _ := toInt64Val(as["refundPaidCents"])
			if paid+asDelta[id] > due {
				return failBusiness(output, "ERR_DUPLICATE_REFUND", fmt.Sprintf("售后单 %s 累计实退 %d 超过应退上限 %d", id, paid+asDelta[id], due), map[string]any{"afterSalesOrderId": id, "refundTotalCents": paid + asDelta[id], "refundDueCents": due})
			}
			newPaid := paid + asDelta[id]
			finStatus := "partial_settled"
			if newPaid == due {
				finStatus = "settled"
			}
			mutations = append(mutations, map[string]any{
				"entity":          "/clearLedger/afterSalesOrder",
				"operation":       "update",
				"id":              id,
				"expectedVersion": toStringVal(as["version"]),
				"fields": map[string]any{
					"refundPaidCents": newPaid,
					"financeStatus":   finStatus,
				},
			})
		}

		if arDelta != 0 || apDelta != 0 {
			adjs := make([]map[string]any, 0, 2)
			if arDelta != 0 {
				adjs = append(adjs, map[string]any{"field": "arBalanceCents", "delta": arDelta, "min": int64(-999999999999), "max": int64(999999999999)})
			}
			if apDelta != 0 {
				adjs = append(adjs, map[string]any{"field": "apBalanceCents", "delta": apDelta, "min": int64(-999999999999), "max": int64(999999999999)})
			}
			mutations = append(mutations, map[string]any{
				"entity":          "/clearLedger/party",
				"operation":       "adjust",
				"id":              partyID,
				"expectedVersion": toStringVal(partyRow["version"]),
				"adjustments":     adjs,
			})
		}

		// Primary record state transition (draft -> confirmed) runs BEFORE block mutations on live platform, bumping version N -> N+1.
		voucherExpVer := toStringVal(record["version"])
		if curVer, vErr := toInt64Val(record["version"]); vErr == nil && curVer > 0 {
			voucherExpVer = fmt.Sprintf("%d", curVer+1)
		}
		mutations = append(mutations, map[string]any{
			"entity":          "/clearLedger/paymentVoucher",
			"operation":       "update",
			"id":              voucherID,
			"expectedVersion": voucherExpVer,
			"fields": map[string]any{
				"unallocatedCents": amountCents - totalSettled,
			},
		})

		output["mutations"] = mutations
		output["result"] = map[string]any{
			"action":            "confirm",
			"voucherNo":         seqBase,
			"totalSettledCents": totalSettled,
			"unallocatedCents":  amountCents - totalSettled,
		}
		return nil
	}

	// Reverse action: append mirror negative arApSettlement rows (ZERO deletes!).
	revCount := 0
	for i, s := range rows {
		if !toBoolVal(s["applied"]) || toBoolVal(s["isReversal"]) {
			continue
		}
		settled, _ := toInt64Val(s["settledCents"])
		if settled <= 0 {
			continue
		}
		revCount++
		totalSettled += settled
		internalOffset := toBoolVal(s["isInternalOffset"])
		targetType := toStringVal(s["targetType"])

		revFields := map[string]any{
			"settlementNo":     fmt.Sprintf("REV-%s-%d", seqBase, i+1),
			"voucherId":        map[string]any{"id": voucherID},
			"targetType":       targetType,
			"settledCents":     -settled,
			"isInternalOffset": internalOffset,
			"isReversal":       true,
			"applied":          true,
			"bizDate":          bizDate,
		}
		if id := extractRefID(s["salesOrderId"]); id != "" {
			revFields["salesOrderId"] = map[string]any{"id": id}
		}
		if id := extractRefID(s["purchaseOrderId"]); id != "" {
			revFields["purchaseOrderId"] = map[string]any{"id": id}
		}
		if id := extractRefID(s["afterSalesOrderId"]); id != "" {
			revFields["afterSalesOrderId"] = map[string]any{"id": id}
		}
		mutations = append(mutations, map[string]any{
			"entity":    "/clearLedger/arApSettlement",
			"operation": "insert",
			"fields":    revFields,
		})

		switch targetType {
		case "sales_order":
			id := extractRefID(s["salesOrderId"])
			if _, exists := soDelta[id]; !exists {
				soOrder = append(soOrder, id)
			}
			soDelta[id] -= settled
			if !internalOffset {
				arDelta += settled
			}
		case "purchase_order":
			id := extractRefID(s["purchaseOrderId"])
			if _, exists := poDelta[id]; !exists {
				poOrder = append(poOrder, id)
			}
			poDelta[id] -= settled
			if !internalOffset {
				apDelta += settled
			}
		case "after_sales":
			id := extractRefID(s["afterSalesOrderId"])
			if _, exists := asDelta[id]; !exists {
				asOrder = append(asOrder, id)
			}
			asDelta[id] -= settled
		case "opening_balance":
			if !internalOffset {
				if direction == "in_receipt" || direction == "refund_in" {
					arDelta += settled
				} else {
					apDelta += settled
				}
			}
		}
	}

	for _, id := range soOrder {
		so := soByID[id]
		cur, _ := toInt64Val(so["settledCents"])
		next := cur + soDelta[id]
		if next < 0 {
			next = 0
		}
		mutations = append(mutations, map[string]any{
			"entity":          "/clearLedger/salesOrder",
			"operation":       "update",
			"id":              id,
			"expectedVersion": toStringVal(so["version"]),
			"fields": map[string]any{
				"settledCents": next,
			},
		})
	}
	for _, id := range poOrder {
		po := poByID[id]
		cur, _ := toInt64Val(po["settledCents"])
		next := cur + poDelta[id]
		if next < 0 {
			next = 0
		}
		mutations = append(mutations, map[string]any{
			"entity":          "/clearLedger/purchaseOrder",
			"operation":       "update",
			"id":              id,
			"expectedVersion": toStringVal(po["version"]),
			"fields": map[string]any{
				"settledCents": next,
			},
		})
	}
	for _, id := range asOrder {
		as := asByID[id]
		paid, _ := toInt64Val(as["refundPaidCents"])
		next := paid + asDelta[id]
		if next < 0 {
			next = 0
		}
		finStatus := "unsettled"
		if next > 0 {
			finStatus = "partial_settled"
		}
		mutations = append(mutations, map[string]any{
			"entity":          "/clearLedger/afterSalesOrder",
			"operation":       "update",
			"id":              id,
			"expectedVersion": toStringVal(as["version"]),
			"fields": map[string]any{
				"refundPaidCents": next,
				"financeStatus":   finStatus,
			},
		})
	}

	if arDelta != 0 || apDelta != 0 {
		adjs := make([]map[string]any, 0, 2)
		if arDelta != 0 {
			adjs = append(adjs, map[string]any{"field": "arBalanceCents", "delta": arDelta, "min": int64(-999999999999), "max": int64(999999999999)})
		}
		if apDelta != 0 {
			adjs = append(adjs, map[string]any{"field": "apBalanceCents", "delta": apDelta, "min": int64(-999999999999), "max": int64(999999999999)})
		}
		mutations = append(mutations, map[string]any{
			"entity":          "/clearLedger/party",
			"operation":       "adjust",
			"id":              partyID,
			"expectedVersion": toStringVal(partyRow["version"]),
			"adjustments":     adjs,
		})
	}

	output["mutations"] = mutations
	output["result"] = map[string]any{
		"action":        "reverse",
		"voucherNo":     seqBase,
		"reversalRows":  revCount,
		"reversedCents": totalSettled,
	}
	return nil
}
