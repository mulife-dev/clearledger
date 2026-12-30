package block

import (
	"context"

	"github.com/muidea/magicBase/internal/modules/blocks/interpreter/pkg/helper"
)

func Handle(ctx context.Context, input map[string]any, output map[string]any) error {
	if err := ctx.Err(); err != nil {
		return err
	}
	record, ok := input["record"].(map[string]any)
	if !ok {
		return failBusiness(output, "ERR_INVALID_INPUT", "缺少销售单记录", nil)
	}
	soID := extractRefID(record["id"])
	storeID := extractRefID(record["storeId"])
	warehouseID := extractRefID(record["warehouseId"])
	customerID := extractRefID(record["customerId"])
	headerDiscount, _ := toInt64Val(record["headerDiscountCents"])
	if soID == "" || storeID == "" || warehouseID == "" || customerID == "" {
		return failBusiness(output, "ERR_INVALID_INPUT", "销售单缺少主键或仓店/客户关联", nil)
	}

	customer := map[string]any{}
	if err := helper.QueryEntityValue(ctx, map[string]any{
		"_entityName":    "party",
		"_entityPkgPath": "/clearLedger",
		"id":             customerID,
	}, customer); err != nil {
		return err
	}
	tier := toStringVal(customer["priceTier"])
	if tier == "" {
		tier = "retail"
	}
	wholesale := isWholesaleTier(tier)
	customerClass := "retail"
	if wholesale {
		customerClass = "wholesale"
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
	preferMemory := true
	allowNegative := false
	for _, p := range policies {
		if extractRefID(p["storeId"]) == storeID {
			if _, ok := p["preferMemoryPrice"]; ok {
				preferMemory = toBoolVal(p["preferMemoryPrice"])
			}
			if _, ok := p["allowNegativeStock"]; ok {
				allowNegative = toBoolVal(p["allowNegativeStock"])
			}
			break
		}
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

	priceBySKUTier := map[string]map[string]any{}
	memBySKU := map[string]int64{}
	availBySKU := map[string]int64{}
	if len(skuIDs) > 0 {
		// Global price books may have storeId=null, so filter by skuId IN (...) and prefer store-specific overrides.
		priceRows, _, err := helper.FilterEntityValue(ctx, map[string]any{
			"_entityName":    "priceBook",
			"_entityPkgPath": "/clearLedger",
			"in":             map[string]any{"skuId": skuIDs},
			"pagination":     map[string]any{"pageNum": 1, "pageSize": 200},
		})
		if err != nil {
			return err
		}
		priceIsStoreSpecific := map[string]bool{}
		for _, pr := range priceRows {
			prStore := extractRefID(pr["storeId"])
			if prStore != "" && prStore != storeID {
				continue
			}
			skuID := extractRefID(pr["skuId"])
			prTier := toStringVal(pr["priceTier"])
			// Strictly shield wholesale tiers from retail customers.
			if !wholesale && (prTier == "wholesale_single" || prTier == "wholesale_pack") {
				continue
			}
			key := skuID + "|" + prTier
			isSpec := prStore == storeID
			if _, exists := priceBySKUTier[key]; !exists || (isSpec && !priceIsStoreSpecific[key]) {
				priceBySKUTier[key] = pr
				priceIsStoreSpecific[key] = isSpec
			}
		}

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
				p, err := toInt64Val(mr["lastUnitPriceCents"])
				if err == nil && p > 0 {
					memBySKU[extractRefID(mr["skuId"])] = p
				}
			}
		}

		balRows, _, err := helper.FilterEntityValue(ctx, map[string]any{
			"_entityName":    "inventoryBalance",
			"_entityPkgPath": "/clearLedger",
			"params":         map[string]any{"warehouseId": warehouseID, "binCode": "DEFAULT"},
			"in":             map[string]any{"skuId": skuIDs},
			"pagination":     map[string]any{"pageNum": 1, "pageSize": 200},
		})
		if err != nil {
			return err
		}
		for _, b := range balRows {
			if extractRefID(b["warehouseId"]) == warehouseID && toStringVal(b["binCode"]) == "DEFAULT" {
				av, _ := toInt64Val(b["availableQty"])
				availBySKU[extractRefID(b["skuId"])] = av
			}
		}
	}

	subtotals := make([]int64, len(lines))
	lineIDs := make([]string, len(lines))
	recPrices := make([]int64, len(lines))
	recSources := make([]string, len(lines))
	var gross int64

	for i, l := range lines {
		lineIDs[i] = extractRefID(l["id"])
		skuID := extractRefID(l["skuId"])
		qty, _ := toInt64Val(l["qty"])
		isGift := toBoolVal(l["isGift"])

		if isGift {
			recPrices[i] = 0
			recSources[i] = "gift"
			subtotals[i] = 0
			continue
		}

		// Resolve price strictly within customer-visible tier set (never expose cost).
		var recPrice int64
		recSource := "manual"
		if preferMemory {
			if mp, ok := memBySKU[skuID]; ok {
				recPrice = mp
				recSource = "party_memory"
			}
		}
		if recPrice == 0 {
			var order []string
			if wholesale {
				order = []string{"wholesale_pack", "wholesale_single"}
			} else if tier == "vip" {
				order = []string{"vip", "retail", "tag"}
			} else {
				order = []string{"retail", "tag"}
			}
			for _, t := range order {
				pr, ok := priceBySKUTier[skuID+"|"+t]
				if !ok {
					continue
				}
				if t == "wholesale_pack" {
					minPack, _ := toInt64Val(pr["minPackQty"])
					if minPack > 0 && qty < minPack {
						continue
					}
				}
				amt, _ := toInt64Val(pr["amountCents"])
				if amt > 0 {
					recPrice = amt
					recSource = t
					break
				}
			}
		}
		dealPrice, _ := toInt64Val(l["dealPriceCents"])
		if dealPrice <= 0 {
			dealPrice = recPrice
		}
		recPrices[i] = recPrice
		recSources[i] = recSource
		subtotals[i] = qty * dealPrice
		gross += subtotals[i]
	}

	discounts, dCode, dMsg := allocateHeaderDiscount(subtotals, lineIDs, headerDiscount)
	if dCode != "" {
		return failBusiness(output, dCode, dMsg, map[string]any{"grossCents": gross, "discountCents": headerDiscount})
	}

	previewLines := make([]map[string]any, 0, len(lines))
	shortageCount := 0
	for i, l := range lines {
		skuID := extractRefID(l["skuId"])
		qty, _ := toInt64Val(l["qty"])
		avail := availBySKU[skuID]
		gap := int64(0)
		if avail < qty {
			gap = qty - avail
			shortageCount++
		}
		previewLines = append(previewLines, map[string]any{
			"lineId":              lineIDs[i],
			"skuId":               skuID,
			"qty":                 qty,
			"recommendedPrice":    recPrices[i],
			"priceSource":         recSources[i],
			"allocatedDiscount":   discounts[i],
			"allocatedNetCents":   subtotals[i] - discounts[i],
			"availableQty":        avail,
			"shortageQty":         gap,
		})
	}

	output["mutations"] = []map[string]any{}
	output["result"] = map[string]any{
		"salesOrderId":       soID,
		"customerClass":      customerClass,
		"allowNegativeStock": allowNegative,
		"grossCents":         gross,
		"discountCents":      headerDiscount,
		"netCents":           gross - headerDiscount,
		"shortageLines":      shortageCount,
		"lines":              previewLines,
	}
	return nil
}
