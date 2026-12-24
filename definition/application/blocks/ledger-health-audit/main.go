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
	// MP-02 upgrade hook: pass params filter for anomaly statuses
	balances, _, err := helper.FilterEntityValue(ctx, map[string]any{
		"_entityName":    "inventoryBalance",
		"_entityPkgPath": "/clearLedger",
		"_pageNum":       1,
		"_pageSize":      100,
	})
	if err != nil {
		return err
	}
	batches, _, err := helper.FilterEntityValue(ctx, map[string]any{
		"_entityName":    "receiptBatch",
		"_entityPkgPath": "/clearLedger",
		"_pageNum":       1,
		"_pageSize":      100,
	})
	if err != nil {
		return err
	}
	afterSales, _, err := helper.FilterEntityValue(ctx, map[string]any{
		"_entityName":    "afterSalesOrder",
		"_entityPkgPath": "/clearLedger",
		"_pageNum":       1,
		"_pageSize":      100,
	})
	if err != nil {
		return err
	}

	negDebt, pendingCost, openBatches, pendingAS := countHealthAnomalies(balances, batches, afterSales)
	output["mutations"] = []map[string]any{}
	output["result"] = map[string]any{
		"negativeDebtCount":  negDebt,
		"pendingCostCount":   pendingCost,
		"openReceiptBatches": openBatches,
		"pendingAfterSales":  pendingAS,
		"summary": fmt.Sprintf(
			"账实巡检：负库存挂账 %d 项，待补进价 %d 项，未结分款批次 %d 批，待验售后 %d 单",
			negDebt, pendingCost, openBatches, pendingAS,
		),
	}
	return nil
}
