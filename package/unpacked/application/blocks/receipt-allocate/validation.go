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

func toOptInt64(raw any) (int64, bool, error) {
	if raw == nil {
		return 0, false, nil
	}
	if s, ok := raw.(string); ok && strings.TrimSpace(s) == "" {
		return 0, false, nil
	}
	n, err := toInt64Val(raw)
	if err != nil {
		return 0, false, err
	}
	return n, true, nil
}

func maxInt64(a, b int64) int64 {
	if a > b {
		return a
	}
	return b
}

func roundHalfUpDiv(num, den int64) int64 {
	if den <= 0 {
		return 0
	}
	if num >= 0 {
		return (num + den/2) / den
	}
	return -(((-num) + den/2) / den)
}

func isPeriodLocked(periods []map[string]any, storeID, bizDate string) error {
	if bizDate == "" {
		return fmt.Errorf("ERR_INVALID_INPUT: 缺少业务日期 bizDate")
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
			return fmt.Errorf("ERR_PERIOD_LOCKED: 业务日期 %s 早于或等于锁账日 %s", bizDate, lockBefore)
		}
	}
	return nil
}

func isArrivedStatus(status string) bool {
	switch status {
	case "good_stocked", "unclassified", "style_only_pending_size", "defective", "wrong_item", "overage":
		return true
	default:
		return false
	}
}

func balanceStatus(onHand, reserved, negDebt int64) string {
	if negDebt > 0 || reserved > onHand {
		return "negative_debt"
	}
	return "normal"
}
