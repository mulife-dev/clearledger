package block

import (
	"fmt"
	"strings"
)

func toStringVal(raw any) string {
	if raw == nil {
		return ""
	}
	t := strings.TrimSpace(fmt.Sprint(raw))
	if t == "<nil>" {
		return ""
	}
	return t
}

func toInt64Val(raw any) int64 {
	switch v := raw.(type) {
	case int:
		return int64(v)
	case int32:
		return int64(v)
	case int64:
		return v
	case float64:
		return int64(v)
	default:
		return 0
	}
}

func countHealthAnomalies(negBalances, pendingBalances, batches, afterSales []map[string]any) (negDebt, pendingCost, openBatches, pendingAS int) {
	for _, b := range negBalances {
		if toInt64Val(b["negativeDebtQty"]) > 0 {
			negDebt++
		}
	}
	for _, b := range pendingBalances {
		if toStringVal(b["costStatus"]) == "pending" {
			pendingCost++
		}
	}
	for _, rb := range batches {
		st := toStringVal(rb["status"])
		if st == "open" || st == "partial" {
			openBatches++
		}
	}
	for _, as := range afterSales {
		gs := toStringVal(as["goodsStatus"])
		if gs == "requested" || gs == "awaiting_return" {
			pendingAS++
		}
	}
	return negDebt, pendingCost, openBatches, pendingAS
}
