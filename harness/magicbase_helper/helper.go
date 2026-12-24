//go:build staged

package helper

import (
	"context"
	"fmt"

	"github.com/muidea/magicBase/internal/harness/engine"
)

func QueryEntityValue(ctx context.Context, query map[string]any, out map[string]any) error {
	scope, ok := engine.RuntimeScopeFromContext(ctx)
	if !ok {
		return fmt.Errorf("missing runtime scope in context")
	}
	return scope.QuerySingle(query, out)
}

func FilterEntityValue(ctx context.Context, filter map[string]any) ([]map[string]any, int64, error) {
	scope, ok := engine.RuntimeScopeFromContext(ctx)
	if !ok {
		return nil, 0, fmt.Errorf("missing runtime scope in context")
	}
	return scope.FilterRows(filter)
}
