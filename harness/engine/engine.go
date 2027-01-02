package engine

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"sync"
)

var businessCodeRe = regexp.MustCompile(`^[A-Z][A-Z0-9_]{1,63}$`)

// BusinessError mirrors magicBase common.ActionBusinessError for structured rejections.
type BusinessError struct {
	BusinessCode string         `json:"businessCode"`
	Message      string         `json:"message"`
	Details      map[string]any `json:"details,omitempty"`
}

func (e *BusinessError) Error() string {
	if e == nil {
		return ""
	}
	return e.BusinessCode + ": " + e.Message
}

type ctxKey struct{}

// WriteTargetRule mirrors magic.script-action-effect/v1 writeTargets entry.
type WriteTargetRule struct {
	Entity     string   `json:"entity"`
	Operations []string `json:"operations"`
	Fields     []string `json:"fields"`
	Actions    []string `json:"actions"`
}

// EffectContract mirrors magic.script-action-effect/v1 binding on an action.
type EffectContract struct {
	APIRevision         string            `json:"apiVersion"`
	ScriptKey           string            `json:"scriptKey"`
	AllowedReadEntities []string          `json:"allowedReadEntities"`
	WriteTargets        []WriteTargetRule `json:"writeTargets"`
	BudgetTier          string            `json:"budgetTier"`
	TimeoutMs           int               `json:"timeoutMs"`
	MaxReadQueries      int               `json:"maxReadQueries"`
	MaxReadPageSize     int               `json:"maxReadPageSize"`
	MaxMutations        int               `json:"maxMutations"`
	MaxCascadeDepth     int               `json:"maxCascadeDepth"`
}

// EffectiveBudgets resolves per-action runtime budgets matching magicBase limits.
func (c EffectContract) EffectiveBudgets() (maxQueries, maxPageSize, maxMutations int) {
	capQ, capPS, capM := 16, 100, 64
	if c.BudgetTier == "batch" {
		capQ, capPS, capM = 32, 200, 200
	}
	maxQueries, maxPageSize, maxMutations = capQ, capPS, capM
	if c.MaxReadQueries > 0 && c.MaxReadQueries <= capQ {
		maxQueries = c.MaxReadQueries
	}
	if c.MaxReadPageSize > 0 && c.MaxReadPageSize <= capPS {
		maxPageSize = c.MaxReadPageSize
	}
	if c.MaxMutations > 0 && c.MaxMutations <= capM {
		maxMutations = c.MaxMutations
	}
	return maxQueries, maxPageSize, maxMutations
}

// Receipt stores the idempotent result of a committed action execution.
type Receipt struct {
	OperationID string
	RequestHash string
	Mutations   int
	Result      map[string]any
}

// BlockFunc is the standard magicBase script entrypoint.
type BlockFunc func(ctx context.Context, input map[string]any, output map[string]any) error

// CallScope tracks read-only helper budget for one script invocation.
type CallScope struct {
	runtime     *Runtime
	allowed     map[string]bool
	queries     int
	maxQ        int
	maxPageSize int
}

type actionTransition struct {
	stateField string
	fromStates map[string]bool
	to         string
}

// Runtime simulates magicBase's deterministic ScriptActionEffect runtime.
type Runtime struct {
	mu          sync.Mutex
	tables      map[string]map[string]map[string]any
	nextID      map[string]int64
	contracts   map[string]EffectContract   // key: "entity:action" or "app:<action>"
	actionTrans map[string]actionTransition // key: "entity:action"
	receipts    map[string]Receipt
}

// NewRuntime creates an empty runtime and loads contracts from clearledger definition JSON.
func NewRuntime(rootDir string) (*Runtime, error) {
	rt := &Runtime{
		tables:      map[string]map[string]map[string]any{},
		nextID:      map[string]int64{},
		contracts:   map[string]EffectContract{},
		actionTrans: map[string]actionTransition{},
		receipts:    map[string]Receipt{},
	}
	if err := rt.loadContracts(rootDir); err != nil {
		return nil, err
	}
	return rt, nil
}

func (rt *Runtime) loadContracts(rootDir string) error {
	entDir := filepath.Join(rootDir, "definition", "application", "entities")
	entries, err := os.ReadDir(entDir)
	if err != nil {
		return fmt.Errorf("read entities dir: %w", err)
	}
	for _, e := range entries {
		if !strings.HasSuffix(e.Name(), ".json") {
			continue
		}
		raw, err := os.ReadFile(filepath.Join(entDir, e.Name()))
		if err != nil {
			return err
		}
		var doc struct {
			Name       string `json:"name"`
			PkgPath    string `json:"pkgPath"`
			WriteRules struct {
				State struct {
					Field string `json:"field"`
				} `json:"state"`
				Actions []struct {
					Key          string          `json:"key"`
					FromStates   []string        `json:"fromStates"`
					To           string          `json:"to"`
					ScriptEffect *EffectContract `json:"scriptEffect"`
				} `json:"actions"`
			} `json:"writeRules"`
		}
		if err := json.Unmarshal(raw, &doc); err != nil {
			return fmt.Errorf("parse %s: %w", e.Name(), err)
		}
		for _, a := range doc.WriteRules.Actions {
			key := doc.PkgPath + "/" + doc.Name + ":" + a.Key
			if a.ScriptEffect != nil {
				rt.contracts[key] = *a.ScriptEffect
			}
			if doc.WriteRules.State.Field != "" && a.To != "" {
				from := make(map[string]bool, len(a.FromStates))
				for _, fs := range a.FromStates {
					from[fs] = true
				}
				rt.actionTrans[key] = actionTransition{
					stateField: doc.WriteRules.State.Field,
					fromStates: from,
					to:         a.To,
				}
			}
		}
	}
	metaRaw, err := os.ReadFile(filepath.Join(rootDir, "definition", "application", "metadata.json"))
	if err != nil {
		return err
	}
	var meta struct {
		Actions []struct {
			Key          string          `json:"key"`
			ScriptEffect *EffectContract `json:"scriptEffect"`
		} `json:"actions"`
	}
	if err := json.Unmarshal(metaRaw, &meta); err != nil {
		return err
	}
	for _, a := range meta.Actions {
		if a.ScriptEffect != nil {
			rt.contracts["app:"+a.Key] = *a.ScriptEffect
		}
	}
	return nil
}

// RuntimeScopeFromContext extracts active helper scope.
func RuntimeScopeFromContext(ctx context.Context) (*CallScope, bool) {
	s, ok := ctx.Value(ctxKey{}).(*CallScope)
	return s, ok
}

func cloneValue(v any) any {
	switch x := v.(type) {
	case map[string]any:
		out := make(map[string]any, len(x))
		for k, val := range x {
			out[k] = cloneValue(val)
		}
		return out
	case []any:
		out := make([]any, len(x))
		for i, val := range x {
			out[i] = cloneValue(val)
		}
		return out
	case []map[string]any:
		out := make([]map[string]any, len(x))
		for i, val := range x {
			out[i] = cloneRow(val)
		}
		return out
	default:
		return x
	}
}

func cloneRow(r map[string]any) map[string]any {
	if r == nil {
		return nil
	}
	out := make(map[string]any, len(r))
	for k, v := range r {
		out[k] = cloneValue(v)
	}
	return out
}

func (rt *Runtime) table(entityPath string) map[string]map[string]any {
	t, ok := rt.tables[entityPath]
	if !ok {
		t = map[string]map[string]any{}
		rt.tables[entityPath] = t
	}
	return t
}

// Seed inserts a test record directly (setting default version=1 if missing).
func (rt *Runtime) Seed(entityPath string, row map[string]any) string {
	rt.mu.Lock()
	defer rt.mu.Unlock()
	if !strings.HasPrefix(entityPath, "/") {
		entityPath = "/clearLedger/" + entityPath
	}
	cp := cloneRow(row)
	id := fmt.Sprint(cp["id"])
	if cp["id"] == nil || id == "" || id == "<nil>" {
		rt.nextID[entityPath]++
		id = strconv.FormatInt(rt.nextID[entityPath]+100000, 10)
		cp["id"] = id
	}
	if cp["version"] == nil {
		cp["version"] = int64(1)
	}
	rt.table(entityPath)[id] = cp
	return id
}

// Get returns a copy of a stored record.
func (rt *Runtime) Get(entityPath, id string) (map[string]any, bool) {
	rt.mu.Lock()
	defer rt.mu.Unlock()
	if !strings.HasPrefix(entityPath, "/") {
		entityPath = "/clearLedger/" + entityPath
	}
	row, ok := rt.table(entityPath)[id]
	if !ok {
		return nil, false
	}
	return cloneRow(row), true
}

// List returns copies of all rows sorted by ID.
func (rt *Runtime) List(entityPath string) []map[string]any {
	rt.mu.Lock()
	defer rt.mu.Unlock()
	if !strings.HasPrefix(entityPath, "/") {
		entityPath = "/clearLedger/" + entityPath
	}
	t := rt.table(entityPath)
	keys := make([]string, 0, len(t))
	for k := range t {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	out := make([]map[string]any, 0, len(keys))
	for _, k := range keys {
		out = append(out, cloneRow(t[k]))
	}
	return out
}

// UpdateVersion advances an existing row's version (used to simulate concurrent writes).
func (rt *Runtime) UpdateVersion(entityPath, id string) {
	rt.mu.Lock()
	defer rt.mu.Unlock()
	if !strings.HasPrefix(entityPath, "/") {
		entityPath = "/clearLedger/" + entityPath
	}
	if row, ok := rt.table(entityPath)[id]; ok {
		v, _ := toInt64(row["version"])
		row["version"] = v + 1
	}
}

// QuerySingle enforces allowedReadEntities and query budget.
func (s *CallScope) QuerySingle(query map[string]any, out map[string]any) error {
	entityPath := entityPathFromQuery(query)
	if !s.allowed[entityPath] {
		return fmt.Errorf("ERR_PERMISSION_DENIED: script attempted unauthorized read on %s", entityPath)
	}
	s.queries++
	if s.queries > s.maxQ {
		return fmt.Errorf("ERR_QUERY_BUDGET_EXCEEDED: script exceeded %d read queries", s.maxQ)
	}
	id := fmt.Sprint(query["id"])
	s.runtime.mu.Lock()
	defer s.runtime.mu.Unlock()
	row, ok := s.runtime.table(entityPath)[id]
	if !ok {
		return fmt.Errorf("ERR_NOT_FOUND: %s id=%s", entityPath, id)
	}
	for k, v := range cloneRow(row) {
		out[k] = v
	}
	return nil
}

func extractAnySlice(raw any) ([]any, bool) {
	switch s := raw.(type) {
	case []any:
		return s, true
	case []string:
		out := make([]any, len(s))
		for i, v := range s {
			out[i] = v
		}
		return out, true
	case []int:
		out := make([]any, len(s))
		for i, v := range s {
			out[i] = v
		}
		return out, true
	case []int64:
		out := make([]any, len(s))
		for i, v := range s {
			out[i] = v
		}
		return out, true
	case []float64:
		out := make([]any, len(s))
		for i, v := range s {
			out[i] = v
		}
		return out, true
	case []map[string]any:
		out := make([]any, len(s))
		for i, v := range s {
			out[i] = v
		}
		return out, true
	default:
		return nil, false
	}
}

func unwrapFilterVal(raw any) string {
	if m, ok := raw.(map[string]any); ok {
		if idVal, hasID := m["id"]; hasID {
			return unwrapFilterVal(idVal)
		}
	}
	if raw == nil {
		return ""
	}
	s := strings.TrimSpace(fmt.Sprint(raw))
	if s == "<nil>" {
		return ""
	}
	return s
}

func rowMatchesEqual(row map[string]any, field string, want any) bool {
	got, exists := row[field]
	if !exists || got == nil {
		return want == nil
	}
	if gb, ok := got.(bool); ok {
		if wb, ok2 := want.(bool); ok2 {
			return gb == wb
		}
		return strconv.FormatBool(gb) == strings.ToLower(unwrapFilterVal(want))
	}
	return unwrapFilterVal(got) == unwrapFilterVal(want)
}

func rowMatchesIn(row map[string]any, field string, wants []any) bool {
	for _, w := range wants {
		if w != nil && rowMatchesEqual(row, field, w) {
			return true
		}
	}
	return false
}

// FilterRows enforces allowedReadEntities, query budget, MP-02 params/in/filters/sort, and maxPageSize.
func (s *CallScope) FilterRows(filter map[string]any) ([]map[string]any, int64, error) {
	entityPath := entityPathFromQuery(filter)
	if !s.allowed[entityPath] {
		return nil, 0, fmt.Errorf("ERR_PERMISSION_DENIED: script attempted unauthorized filter on %s", entityPath)
	}
	s.queries++
	if s.queries > s.maxQ {
		return nil, 0, fmt.Errorf("ERR_QUERY_BUDGET_EXCEEDED: script exceeded %d read queries", s.maxQ)
	}
	maxPS := s.maxPageSize
	if maxPS <= 0 {
		maxPS = 100
	}
	pageSize := maxPS
	pageNum := 1
	if pMap, ok := filter["pagination"].(map[string]any); ok {
		if ps, has := pMap["pageSize"]; has {
			n, _ := toInt64(ps)
			if n > 0 {
				if int(n) > maxPS {
					return nil, 0, fmt.Errorf("ERR_QUERY_BUDGET_EXCEEDED: pageSize %d exceeds %d", n, maxPS)
				}
				pageSize = int(n)
			}
		}
		if pn, has := pMap["pageNum"]; has {
			n, _ := toInt64(pn)
			if n > 0 {
				pageNum = int(n)
			}
		}
	}

	type eqCond struct {
		field string
		val   any
	}
	type inCond struct {
		field string
		vals  []any
	}
	var eqs []eqCond
	var ins []inCond
	emptyResult := false

	if rawParams, has := filter["params"]; has && rawParams != nil {
		pMap, ok := rawParams.(map[string]any)
		if !ok {
			return nil, 0, fmt.Errorf("ERR_INVALID_FILTER: params must be map")
		}
		for k, v := range pMap {
			eqs = append(eqs, eqCond{field: k, val: v})
		}
	}
	if rawIn, has := filter["in"]; has && rawIn != nil {
		iMap, ok := rawIn.(map[string]any)
		if !ok {
			return nil, 0, fmt.Errorf("ERR_INVALID_FILTER: in must be map")
		}
		for k, v := range iMap {
			items, ok := extractAnySlice(v)
			if !ok {
				return nil, 0, fmt.Errorf("ERR_INVALID_FILTER: in.%s must be slice", k)
			}
			if len(items) == 0 {
				emptyResult = true
				continue
			}
			if len(items) > 200 {
				return nil, 0, fmt.Errorf("ERR_QUERY_BUDGET_EXCEEDED: in.%s exceeds 200 values", k)
			}
			ins = append(ins, inCond{field: k, vals: items})
		}
	}
	if rawFilters, has := filter["filters"]; has && rawFilters != nil {
		items, ok := extractAnySlice(rawFilters)
		if !ok {
			return nil, 0, fmt.Errorf("ERR_INVALID_FILTER: filters must be slice")
		}
		if len(items) > 32 {
			return nil, 0, fmt.Errorf("ERR_QUERY_BUDGET_EXCEEDED: filters exceeds 32 clauses")
		}
		for _, item := range items {
			clause, ok := item.(map[string]any)
			if !ok || clause == nil {
				return nil, 0, fmt.Errorf("ERR_INVALID_FILTER: filter item must be map")
			}
			fieldName := strings.TrimSpace(fmt.Sprint(clause["field"]))
			op := strings.TrimSpace(fmt.Sprint(clause["operator"]))
			switch op {
			case "eq":
				eqs = append(eqs, eqCond{field: fieldName, val: clause["value"]})
			case "in":
				rawVals, hasVals := clause["values"]
				if !hasVals {
					rawVals = clause["value"]
				}
				vals, ok := extractAnySlice(rawVals)
				if !ok {
					return nil, 0, fmt.Errorf("ERR_INVALID_FILTER: filter in values must be slice")
				}
				if len(vals) == 0 {
					emptyResult = true
					continue
				}
				if len(vals) > 200 {
					return nil, 0, fmt.Errorf("ERR_QUERY_BUDGET_EXCEEDED: filter in exceeds 200 values")
				}
				ins = append(ins, inCond{field: fieldName, vals: vals})
			default:
				return nil, 0, fmt.Errorf("ERR_INVALID_FILTER: unsupported operator %s", op)
			}
		}
	}
	if emptyResult {
		return []map[string]any{}, 0, nil
	}

	allRows := s.runtime.List(entityPath)
	matched := make([]map[string]any, 0, len(allRows))
	for _, row := range allRows {
		ok := true
		for _, c := range eqs {
			if !rowMatchesEqual(row, c.field, c.val) {
				ok = false
				break
			}
		}
		if !ok {
			continue
		}
		for _, c := range ins {
			if !rowMatchesIn(row, c.field, c.vals) {
				ok = false
				break
			}
		}
		if ok {
			matched = append(matched, row)
		}
	}

	if sortField, ok := filter["_sortField"].(string); ok && strings.TrimSpace(sortField) != "" {
		sortAsc, _ := filter["_sortAsc"].(bool)
		sort.SliceStable(matched, func(i, j int) bool {
			li := unwrapFilterVal(matched[i][sortField])
			lj := unwrapFilterVal(matched[j][sortField])
			if sortAsc {
				return li < lj
			}
			return li > lj
		})
	}

	start := (pageNum - 1) * pageSize
	if start >= len(matched) {
		return []map[string]any{}, 0, nil
	}
	end := start + pageSize
	if end > len(matched) {
		end = len(matched)
	}
	pageRows := matched[start:end]
	return pageRows, int64(len(pageRows)), nil
}

func entityPathFromQuery(q map[string]any) string {
	pkg := strings.TrimSpace(fmt.Sprint(q["_entityPkgPath"]))
	name := strings.TrimSpace(fmt.Sprint(q["_entityName"]))
	if !strings.HasPrefix(pkg, "/") {
		pkg = "/" + pkg
	}
	return pkg + "/" + name
}

func toInt64(raw any) (int64, error) {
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
		return strconv.ParseInt(strings.TrimSpace(v), 10, 64)
	default:
		return strconv.ParseInt(strings.TrimSpace(fmt.Sprint(v)), 10, 64)
	}
}

func hashRequest(contractKey, recordID, action string, params map[string]any) string {
	b, _ := json.Marshal(map[string]any{
		"contract": contractKey,
		"recordId": recordID,
		"action":   action,
		"params":   params,
	})
	h := sha256.Sum256(b)
	return hex.EncodeToString(h[:])
}

// ExecuteAction runs a production block under full magicBase contract enforcement:
// idempotency receipts, allowedReadEntities, query<=16, mutations<=64, writeTargets whitelist,
// no delete, expectedVersion optimistic lock, adjust min/max bounds, and atomic rollback.
func (rt *Runtime) ExecuteAction(
	ctx context.Context,
	operationID string,
	entityPath string,
	recordID string,
	action string,
	params map[string]any,
	fn BlockFunc,
	transitionTo string,
	stateField string,
) (Receipt, error) {
	contractKey := entityPath + ":" + action
	if entityPath == "app" {
		contractKey = "app:" + action
	}
	contract, ok := rt.contracts[contractKey]
	if !ok {
		return Receipt{}, fmt.Errorf("ERR_NO_CONTRACT: missing scriptEffect contract for %s", contractKey)
	}
	reqHash := hashRequest(contractKey, recordID, action, params)
	if operationID != "" {
		rt.mu.Lock()
		prev, exists := rt.receipts[operationID]
		rt.mu.Unlock()
		if exists {
			if prev.RequestHash != reqHash {
				return Receipt{}, fmt.Errorf("ERR_IDEMPOTENCY_CONFLICT: operationId %s reused with different payload", operationID)
			}
			return prev, nil
		}
	}

	var record map[string]any
	if entityPath != "app" {
		var found bool
		record, found = rt.Get(entityPath, recordID)
		if !found {
			return Receipt{}, fmt.Errorf("ERR_NOT_FOUND: %s id=%s", entityPath, recordID)
		}
	}

	allowed := make(map[string]bool, len(contract.AllowedReadEntities))
	for _, r := range contract.AllowedReadEntities {
		allowed[r] = true
	}
	maxQ, maxPS, maxMuts := contract.EffectiveBudgets()
	scope := &CallScope{runtime: rt, allowed: allowed, maxQ: maxQ, maxPageSize: maxPS}
	callCtx := context.WithValue(ctx, ctxKey{}, scope)

	input := map[string]any{"action": action}
	if record != nil {
		input["record"] = record
	}
	if params != nil {
		input["input"] = cloneRow(params)
	}
	output := map[string]any{}
	if err := fn(callCtx, input, output); err != nil {
		return Receipt{}, err
	}

	// Enforce MP-05 structured ActionBusinessError contract.
	if rawErr, hasErr := output["error"]; hasErr && rawErr != nil {
		encoded, err := json.Marshal(rawErr)
		if err != nil {
			return Receipt{}, fmt.Errorf("ERR_INVALID_BUSINESS_ERROR: unserializable output.error: %w", err)
		}
		var bErr struct {
			BusinessCode string          `json:"businessCode"`
			Message      string          `json:"message"`
			Details      json.RawMessage `json:"details"`
		}
		if err := json.Unmarshal(encoded, &bErr); err != nil {
			return Receipt{}, fmt.Errorf("ERR_INVALID_BUSINESS_ERROR: malformed output.error: %w", err)
		}
		if !businessCodeRe.MatchString(bErr.BusinessCode) {
			return Receipt{}, fmt.Errorf("ERR_INVALID_BUSINESS_ERROR: invalid businessCode %q", bErr.BusinessCode)
		}
		if strings.TrimSpace(bErr.Message) == "" || len(bErr.Message) > 512 {
			return Receipt{}, fmt.Errorf("ERR_INVALID_BUSINESS_ERROR: invalid message length %d", len(bErr.Message))
		}
		if len(bErr.Details) > 4096 {
			return Receipt{}, fmt.Errorf("ERR_INVALID_BUSINESS_ERROR: details exceeds 4 KiB (%d bytes)", len(bErr.Details))
		}
		var detailsMap map[string]any
		if len(bErr.Details) > 0 && string(bErr.Details) != "null" {
			if err := json.Unmarshal(bErr.Details, &detailsMap); err != nil {
				return Receipt{}, fmt.Errorf("ERR_INVALID_BUSINESS_ERROR: details must be JSON object: %w", err)
			}
		}
		return Receipt{}, &BusinessError{
			BusinessCode: bErr.BusinessCode,
			Message:      bErr.Message,
			Details:      detailsMap,
		}
	}

	// Check result size <= 16 KiB
	var res map[string]any
	if rawRes, ok := output["result"].(map[string]any); ok {
		b, err := json.Marshal(rawRes)
		if err != nil {
			return Receipt{}, err
		}
		if len(b) > 16*1024 {
			return Receipt{}, fmt.Errorf("ERR_RESULT_TOO_LARGE: %d bytes > 16 KiB", len(b))
		}
		res = cloneRow(rawRes)
	}

	rawMuts, _ := output["mutations"].([]map[string]any)
	if len(rawMuts) > maxMuts {
		return Receipt{}, fmt.Errorf("ERR_MUTATION_BUDGET_EXCEEDED: %d mutations > %d", len(rawMuts), maxMuts)
	}

	// Build write target lookup
	wtByEntity := map[string]struct {
		ops     map[string]bool
		fields  map[string]bool
		actions map[string]bool
	}{}
	for _, wt := range contract.WriteTargets {
		ops := map[string]bool{}
		for _, o := range wt.Operations {
			ops[o] = true
		}
		flds := map[string]bool{}
		for _, f := range wt.Fields {
			flds[f] = true
		}
		acts := map[string]bool{}
		for _, a := range wt.Actions {
			acts[a] = true
		}
		wtByEntity[wt.Entity] = struct {
			ops     map[string]bool
			fields  map[string]bool
			actions map[string]bool
		}{ops: ops, fields: flds, actions: acts}
	}

	// Short atomic transaction: snapshot, validate & apply all mutations, rollback on any error.
	rt.mu.Lock()
	defer rt.mu.Unlock()
	backupTables := make(map[string]map[string]map[string]any, len(rt.tables))
	for tname, rows := range rt.tables {
		bc := make(map[string]map[string]any, len(rows))
		for id, r := range rows {
			bc[id] = cloneRow(r)
		}
		backupTables[tname] = bc
	}
	backupNextID := make(map[string]int64, len(rt.nextID))
	for k, v := range rt.nextID {
		backupNextID[k] = v
	}
	rollback := func(err error) (Receipt, error) {
		rt.tables = backupTables
		rt.nextID = backupNextID
		return Receipt{}, err
	}

	// Apply primary record state transition BEFORE block mutations (matching live platform order).
	if entityPath != "app" && transitionTo != "" && stateField != "" {
		if mainRow, ok := rt.table(entityPath)[recordID]; ok {
			mainRow[stateField] = transitionTo
			cv, _ := toInt64(mainRow["version"])
			mainRow["version"] = cv + 1
		}
	}

	for idx, m := range rawMuts {
		ent := fmt.Sprint(m["entity"])
		op := fmt.Sprint(m["operation"])
		if op == "delete" {
			return rollback(fmt.Errorf("ERR_FORBIDDEN_OP: mutation #%d attempted forbidden delete on %s", idx, ent))
		}
		wt, ok := wtByEntity[ent]
		if !ok || !wt.ops[op] {
			return rollback(fmt.Errorf("ERR_WRITE_TARGET_DENIED: mutation #%d %s on %s not permitted", idx, op, ent))
		}
		switch op {
		case "insert":
			fields, _ := m["fields"].(map[string]any)
			for fk := range fields {
				if !wt.fields[fk] {
					return rollback(fmt.Errorf("ERR_WRITE_FIELD_DENIED: insert %s.%s not allowed", ent, fk))
				}
			}
			cp := cloneRow(fields)
			rt.nextID[ent]++
			id := fmt.Sprint(cp["id"])
			if cp["id"] == nil || id == "" || id == "<nil>" {
				id = strconv.FormatInt(rt.nextID[ent]+900000, 10)
				cp["id"] = id
			}
			if cp["version"] == nil {
				cp["version"] = int64(1)
			}
			rt.table(ent)[id] = cp
		case "update":
			id := fmt.Sprint(m["id"])
			expVer := strings.TrimSpace(fmt.Sprint(m["expectedVersion"]))
			row, exists := rt.table(ent)[id]
			if !exists {
				return rollback(fmt.Errorf("ERR_NOT_FOUND: update %s id=%s", ent, id))
			}
			curVer, _ := toInt64(row["version"])
			if expVer == "" || expVer != strconv.FormatInt(curVer, 10) {
				return rollback(fmt.Errorf("ERR_VERSION_CONFLICT: %s id=%s expected=%s actual=%d", ent, id, expVer, curVer))
			}
			fields, _ := m["fields"].(map[string]any)
			for fk, fv := range fields {
				if !wt.fields[fk] {
					return rollback(fmt.Errorf("ERR_WRITE_FIELD_DENIED: update %s.%s not allowed", ent, fk))
				}
				row[fk] = cloneValue(fv)
			}
			row["version"] = curVer + 1
		case "adjust":
			id := fmt.Sprint(m["id"])
			expVer := strings.TrimSpace(fmt.Sprint(m["expectedVersion"]))
			row, exists := rt.table(ent)[id]
			if !exists {
				return rollback(fmt.Errorf("ERR_NOT_FOUND: adjust %s id=%s", ent, id))
			}
			curVer, _ := toInt64(row["version"])
			if expVer == "" || expVer != strconv.FormatInt(curVer, 10) {
				return rollback(fmt.Errorf("ERR_VERSION_CONFLICT: %s id=%s expected=%s actual=%d", ent, id, expVer, curVer))
			}
			adjs, _ := m["adjustments"].([]map[string]any)
			for _, a := range adjs {
				fk := fmt.Sprint(a["field"])
				if !wt.fields[fk] {
					return rollback(fmt.Errorf("ERR_WRITE_FIELD_DENIED: adjust %s.%s not allowed", ent, fk))
				}
				cur, _ := toInt64(row[fk])
				delta, _ := toInt64(a["delta"])
				next := cur + delta
				if minV, hasMin := a["min"]; hasMin {
					mn, _ := toInt64(minV)
					if next < mn {
						return rollback(fmt.Errorf("ERR_BOUND_VIOLATION: %s.%s %d < min %d", ent, fk, next, mn))
					}
				}
				if maxV, hasMax := a["max"]; hasMax {
					mx, _ := toInt64(maxV)
					if next > mx {
						return rollback(fmt.Errorf("ERR_BOUND_VIOLATION: %s.%s %d > max %d", ent, fk, next, mx))
					}
				}
				row[fk] = next
			}
			row["version"] = curVer + 1
		case "action":
			id := fmt.Sprint(m["id"])
			actKey := strings.TrimSpace(fmt.Sprint(m["action"]))
			expVer := strings.TrimSpace(fmt.Sprint(m["expectedVersion"]))
			if actKey == "" || !wt.actions[actKey] {
				return rollback(fmt.Errorf("ERR_WRITE_ACTION_DENIED: action %s on %s not permitted", actKey, ent))
			}
			row, exists := rt.table(ent)[id]
			if !exists {
				return rollback(fmt.Errorf("ERR_NOT_FOUND: action %s id=%s", ent, id))
			}
			curVer, _ := toInt64(row["version"])
			if expVer == "" || expVer != strconv.FormatInt(curVer, 10) {
				return rollback(fmt.Errorf("ERR_VERSION_CONFLICT: %s id=%s expected=%s actual=%d", ent, id, expVer, curVer))
			}
			tr, hasTr := rt.actionTrans[ent+":"+actKey]
			if !hasTr {
				return rollback(fmt.Errorf("ERR_ACTION_NOT_FOUND: transition %s:%s not declared", ent, actKey))
			}
			if len(tr.fromStates) > 0 {
				curState := strings.TrimSpace(fmt.Sprint(row[tr.stateField]))
				if !tr.fromStates[curState] {
					return rollback(fmt.Errorf("ERR_INVALID_STATE: %s id=%s state=%s cannot execute %s", ent, id, curState, actKey))
				}
			}
			row[tr.stateField] = tr.to
			row["version"] = curVer + 1
		}
	}

	rcpt := Receipt{
		OperationID: operationID,
		RequestHash: reqHash,
		Mutations:   len(rawMuts),
		Result:      res,
	}
	if operationID != "" {
		rt.receipts[operationID] = rcpt
	}
	return rcpt, nil
}
