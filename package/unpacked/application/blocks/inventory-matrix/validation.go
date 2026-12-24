package block

import (
	"fmt"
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
