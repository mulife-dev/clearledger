package block

import (
	"fmt"
	"strconv"
	"strings"
)

func extractRefID(raw any) string {
	switch v := raw.(type) {
	case nil:
		return ""
	case map[string]any:
		return extractRefID(v["id"])
	case string:
		t := strings.TrimSpace(v)
		if t == "" || t == "<nil>" {
			return ""
		}
		return t
	default:
		t := strings.TrimSpace(fmt.Sprint(v))
		if t == "" || t == "<nil>" {
			return ""
		}
		return t
	}
}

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

func toBoolVal(raw any) bool {
	if b, ok := raw.(bool); ok {
		return b
	}
	return strings.EqualFold(toStringVal(raw), "true")
}

func toInt64Val(raw any) (int64, error) {
	switch v := raw.(type) {
	case nil:
		return 0, nil
	case int:
		return int64(v), nil
	case int32:
		return int64(v), nil
	case int64:
		return v, nil
	case float64:
		return int64(v), nil
	case string:
		t := strings.TrimSpace(v)
		if t == "" {
			return 0, nil
		}
		return strconv.ParseInt(t, 10, 64)
	default:
		return strconv.ParseInt(strings.TrimSpace(fmt.Sprint(v)), 10, 64)
	}
}

func maxInt64(a, b int64) int64 {
	if a > b {
		return a
	}
	return b
}

func failBusiness(output map[string]any, code, message string, details map[string]any) error {
	errObj := map[string]any{
		"businessCode": code,
		"message":      message,
	}
	if len(details) > 0 {
		errObj["details"] = details
	}
	output["error"] = errObj
	return nil
}

func appendUnique(dst []string, seen map[string]bool, val string) []string {
	if val == "" || seen[val] {
		return dst
	}
	seen[val] = true
	return append(dst, val)
}

func isPeriodLocked(periods []map[string]any, storeID, bizDate string) (string, string) {
	if bizDate == "" {
		return "ERR_INVALID_INPUT", "缺少业务日期 bizDate"
	}
	for _, p := range periods {
		if extractRefID(p["storeId"]) != storeID {
			continue
		}
		if toStringVal(p["status"]) != "locked" {
			continue
		}
		lockBefore := toStringVal(p["lockBeforeDate"])
		if lockBefore != "" && bizDate <= lockBefore {
			return "ERR_PERIOD_LOCKED", fmt.Sprintf("业务日期 %s 早于或等于锁账日 %s", bizDate, lockBefore)
		}
	}
	return "", ""
}

func balanceStatus(onHand, reserved, negDebt int64) string {
	if negDebt > 0 || reserved > onHand {
		return "negative_debt"
	}
	return "normal"
}

func compareIDLess(a, b string) bool {
	an, aerr := strconv.ParseInt(a, 10, 64)
	bn, berr := strconv.ParseInt(b, 10, 64)
	if aerr == nil && berr == nil {
		return an < bn
	}
	return a < b
}

func allocateHeaderDiscount(subtotals []int64, ids []string, discount int64) ([]int64, string, string) {
	if discount < 0 {
		return nil, "ERR_INVALID_INPUT", "整单优惠不能为负数"
	}
	var sum int64
	for _, s := range subtotals {
		if s < 0 {
			return nil, "ERR_INVALID_INPUT", "明细小计不能为负数"
		}
		sum += s
	}
	out := make([]int64, len(subtotals))
	if sum == 0 {
		if discount != 0 {
			return nil, "ERR_INVALID_INPUT", "零金额订单（如全赠品）不允许设置非零整单优惠"
		}
		return out, "", ""
	}
	if discount > sum {
		return nil, "ERR_INVALID_INPUT", fmt.Sprintf("整单优惠 %d 超过明细合计 %d", discount, sum)
	}
	var allocated int64
	bestIdx := 0
	for i, s := range subtotals {
		d := (discount * s) / sum
		out[i] = d
		allocated += d
		if s > subtotals[bestIdx] || (s == subtotals[bestIdx] && compareIDLess(ids[i], ids[bestIdx])) {
			bestIdx = i
		}
	}
	out[bestIdx] += discount - allocated
	return out, "", ""
}
