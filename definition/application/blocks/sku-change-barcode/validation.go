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
