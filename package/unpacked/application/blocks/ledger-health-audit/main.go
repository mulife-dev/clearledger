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
	negBalances, _, err := helper.FilterEntityValue(ctx, map[string]any{
		"_entityName":    "inventoryBalance",
		"_entityPkgPath": "/clearLedger",
		"params":         map[string]any{"status": "negative_debt"},
		"pagination":     map[string]any{"pageNum": 1, "pageSize": 200},
	})
	if err != nil {
		return err
	}
	pendingBalances, _, err := helper.FilterEntityValue(ctx, map[string]any{
		"_entityName":    "inventoryBalance",
		"_entityPkgPath": "/clearLedger",
		"params":         map[string]any{"costStatus": "pending"},
		"pagination":     map[string]any{"pageNum": 1, "pageSize": 200},
	})
	if err != nil {
		return err
	}
	pendingLines, _, err := helper.FilterEntityValue(ctx, map[string]any{
		"_entityName":    "purchaseLine",
		"_entityPkgPath": "/clearLedger",
		"params":         map[string]any{"costStatus": "pending"},
		"pagination":     map[string]any{"pageNum": 1, "pageSize": 200},
	})
	if err != nil {
		return err
	}
	batches, _, err := helper.FilterEntityValue(ctx, map[string]any{
		"_entityName":    "receiptBatch",
		"_entityPkgPath": "/clearLedger",
		"in":             map[string]any{"status": []string{"open", "partial"}},
		"pagination":     map[string]any{"pageNum": 1, "pageSize": 200},
	})
	if err != nil {
		return err
	}
	afterSales, _, err := helper.FilterEntityValue(ctx, map[string]any{
		"_entityName":    "afterSalesOrder",
		"_entityPkgPath": "/clearLedger",
		"in":             map[string]any{"goodsStatus": []string{"requested", "awaiting_return"}},
		"pagination":     map[string]any{"pageNum": 1, "pageSize": 200},
	})
	if err != nil {
		return err
	}

	negDebt, pendingCost, openBatches, pendingAS := countHealthAnomalies(negBalances, pendingBalances, batches, afterSales)
	pendingPOLines := 0
	for _, pl := range pendingLines {
		if toStringVal(pl["costStatus"]) == "pending" {
			pendingPOLines++
		}
	}
	output["mutations"] = []map[string]any{}
	output["result"] = map[string]any{
		"negativeDebtCount":    negDebt,
		"pendingCostCount":     pendingCost,
		"pendingPurchaseLines": pendingPOLines,
		"openReceiptBatches":   openBatches,
		"pendingAfterSales":    pendingAS,
		"summary": fmt.Sprintf(
			"账实巡检：负库存挂账 %d 项，待补成本余额 %d 项，待补进价采购行 %d 行，未结分款批次 %d 批，待验售后 %d 单",
			negDebt, pendingCost, pendingPOLines, openBatches, pendingAS,
		),
	}
	return nil
}
