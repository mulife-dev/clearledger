package block

import (
	"context"
	"fmt"
	"strings"

	"github.com/muidea/magicBase/internal/modules/blocks/interpreter/pkg/helper"
)

func Handle(ctx context.Context, input map[string]any, output map[string]any) error {
	if err := ctx.Err(); err != nil {
		return err
	}
	action := toStringVal(input["action"])
	if action != "change-barcode" {
		output["mutations"] = []map[string]any{}
		return nil
	}
	record, ok := input["record"].(map[string]any)
	if !ok {
		return failBusiness(output, "ERR_INVALID_INPUT", "缺少 SKU 记录", nil)
	}
	skuID := extractRefID(record["id"])
	if skuID == "" {
		return failBusiness(output, "ERR_INVALID_INPUT", "SKU 缺少主键 id", nil)
	}
	if status := toStringVal(record["status"]); status != "active" {
		return failBusiness(output, "ERR_INVALID_STATE", fmt.Sprintf("仅 active 状态的 SKU 允许变更条码（当前 %s）", status), map[string]any{"status": status})
	}
	expectedVersion, err := toInt64Val(record["version"])
	if err != nil || expectedVersion <= 0 {
		return failBusiness(output, "ERR_INVALID_INPUT", "SKU 缺少有效 version", nil)
	}

	params, ok := input["input"].(map[string]any)
	if !ok {
		return failBusiness(output, "ERR_INVALID_INPUT", "缺少新条码参数 input", nil)
	}
	newBarcode := strings.TrimSpace(toStringVal(params["barcode"]))
	if newBarcode == "" {
		return failBusiness(output, "ERR_INVALID_INPUT", "新条码 barcode 不能为空", nil)
	}
	if len(newBarcode) > 64 {
		return failBusiness(output, "ERR_INVALID_INPUT", "新条码长度超过 64 字符上限", map[string]any{"length": len(newBarcode)})
	}

	existingSKUs, _, err := helper.FilterEntityValue(ctx, map[string]any{
		"_entityName":    "skuItem",
		"_entityPkgPath": "/clearLedger",
		"params":         map[string]any{"barcode": newBarcode},
		"pagination":     map[string]any{"pageNum": 1, "pageSize": 100},
	})
	if err != nil {
		return err
	}
	for _, s := range existingSKUs {
		otherID := extractRefID(s["id"])
		if otherID == skuID {
			continue
		}
		if toStringVal(s["barcode"]) == newBarcode {
			return failBusiness(output, "ERR_INVALID_INPUT", fmt.Sprintf("条码 %s 已被 SKU %s 占用", newBarcode, otherID), map[string]any{"barcode": newBarcode, "conflictSkuId": otherID})
		}
	}

	oldBarcode := toStringVal(record["barcode"])
	output["mutations"] = []map[string]any{
		{
			"entity":          "/clearLedger/skuItem",
			"operation":       "update",
			"id":              skuID,
			"expectedVersion": toStringVal(record["version"]),
			"fields": map[string]any{
				"barcode": newBarcode,
			},
		},
	}
	output["result"] = map[string]any{
		"skuId":      skuID,
		"oldBarcode": oldBarcode,
		"barcode":    newBarcode,
	}
	return nil
}
