//go:build staged

package suites

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"strings"
	"testing"

	aftersalesinspect "github.com/muidea/magicBase/blocks/after_sales_inspect"
	inventorymatrix "github.com/muidea/magicBase/blocks/inventory_matrix"
	ledgerhealthaudit "github.com/muidea/magicBase/blocks/ledger_health_audit"
	openingcommit "github.com/muidea/magicBase/blocks/opening_commit"
	paymentsettlereverse "github.com/muidea/magicBase/blocks/payment_settle_reverse"
	purchaseconfirm "github.com/muidea/magicBase/blocks/purchase_confirm"
	purchasepricepatch "github.com/muidea/magicBase/blocks/purchase_price_patch"
	receiptallocate "github.com/muidea/magicBase/blocks/receipt_allocate"
	salespreviewquote "github.com/muidea/magicBase/blocks/sales_preview_quote"
	salesreserverel "github.com/muidea/magicBase/blocks/sales_reserve_release"
	shipmentdispatch "github.com/muidea/magicBase/blocks/shipment_dispatch"
	skuchangebarcode "github.com/muidea/magicBase/blocks/sku_change_barcode"
	"github.com/muidea/magicBase/internal/harness/engine"
)

func mustRuntime(t *testing.T) *engine.Runtime {
	t.Helper()
	root := os.Getenv("CLEARLEDGER_ROOT")
	if root == "" {
		t.Fatal("CLEARLEDGER_ROOT not set")
	}
	rt, err := engine.NewRuntime(root)
	if err != nil {
		t.Fatalf("NewRuntime: %v", err)
	}
	return rt
}

func seedBase(t *testing.T, rt *engine.Runtime, allowNeg bool, lockedBefore string) {
	t.Helper()
	rt.Seed("store", map[string]any{"id": "101", "storeCode": "STR-0001", "name": "总店", "status": "active"})
	rt.Seed("warehouse", map[string]any{"id": "201", "warehouseCode": "WH-0001", "name": "主仓", "ledgerSeq": int64(0), "status": "active"})
	rt.Seed("storePolicy", map[string]any{
		"id": "1", "policyKey": "POL-101", "storeId": "101",
		"allowNegativeStock": allowNeg, "preferMemoryPrice": true,
		"costMethod": "moving_weighted_avg", "delayedPriceStrategy": "strategy_b_diff",
	})
	status := "open"
	if lockedBefore != "" {
		status = "locked"
	}
	rt.Seed("accountingPeriod", map[string]any{
		"id": "1", "periodKey": "PER-101", "storeId": "101",
		"lockBeforeDate": lockedBefore, "status": status,
	})
	rt.Seed("spuStyle", map[string]any{"id": "301", "styleCode": "SPU-001", "name": "立领针织衫", "status": "active"})
	rt.Seed("skuItem", map[string]any{"id": "401", "skuCode": "SKU-401", "spuId": "301", "colorName": "米白", "sizeSystem": "alpha", "sizeRaw": "M"})
	rt.Seed("skuItem", map[string]any{"id": "402", "skuCode": "SKU-402", "spuId": "301", "colorName": "藏青", "sizeSystem": "alpha", "sizeRaw": "L"})
	rt.Seed("party", map[string]any{"id": "501", "partyCode": "PTY-SUP", "partyType": "supplier", "name": "杭城档口", "priceTier": "wholesale_single", "arBalanceCents": int64(0), "apBalanceCents": int64(0)})
	rt.Seed("party", map[string]any{"id": "502", "partyCode": "PTY-RET", "partyType": "customer", "name": "林小姐", "priceTier": "retail", "arBalanceCents": int64(0), "apBalanceCents": int64(0)})
	rt.Seed("party", map[string]any{"id": "503", "partyCode": "PTY-WHL", "partyType": "customer", "name": "二批张总", "priceTier": "wholesale_single", "arBalanceCents": int64(0), "apBalanceCents": int64(0)})
	rt.Seed("priceBook", map[string]any{"id": "1", "priceKey": "P1", "skuId": "401", "priceTier": "retail", "amountCents": int64(20000), "minPackQty": int64(0)})
	rt.Seed("priceBook", map[string]any{"id": "2", "priceKey": "P2", "skuId": "401", "priceTier": "wholesale_single", "amountCents": int64(12000), "minPackQty": int64(0)})
	rt.Seed("priceBook", map[string]any{"id": "3", "priceKey": "P3", "skuId": "401", "priceTier": "wholesale_pack", "amountCents": int64(10000), "minPackQty": int64(5)})
}

func seedStock(rt *engine.Runtime, id, skuID string, onHand, avgCost int64) {
	rt.Seed("inventoryBalance", map[string]any{
		"id": id, "balanceKey": "201|" + skuID + "|DEFAULT", "warehouseId": "201", "skuId": skuID, "binCode": "DEFAULT",
		"onHandGood": onHand, "reservedQty": int64(0), "availableQty": onHand, "pendingShipQty": int64(0),
		"purchaseInTransit": int64(0), "transferInTransit": int64(0), "returnPendingInspect": int64(0),
		"defectiveQty": int64(0), "borrowedInQty": int64(0), "lentOutQty": int64(0), "negativeDebtQty": int64(0),
		"movingAvgCostCents": avgCost, "costStatus": "confirmed", "status": "normal",
	})
}

func mustInt64(t *testing.T, m map[string]any, k string) int64 {
	t.Helper()
	switch v := m[k].(type) {
	case int64:
		return v
	case int:
		return int64(v)
	case float64:
		return int64(v)
	default:
		t.Fatalf("field %s unexpected type %T (%v)", k, m[k], m[k])
		return 0
	}
}

func Test01_OpeningStockZeroAP_Invariant6(t *testing.T) {
	rt := mustRuntime(t)
	seedBase(t, rt, false, "")
	rt.Seed("openingStockBatch", map[string]any{"id": "1001", "batchNo": "OB-001", "storeId": "101", "warehouseId": "201", "bizDate": "2026-12-24", "status": "draft"})
	rt.Seed("openingStockLine", map[string]any{"id": "1101", "batchId": "1001", "skuId": "401", "binCode": "DEFAULT", "qty": int64(10), "unitCostCents": int64(8000)})

	_, err := rt.ExecuteAction(context.Background(), "op-ob-1", "/clearLedger/openingStockBatch", "1001", "commit", nil, openingcommit.Handle, "committed", "status")
	if err != nil {
		t.Fatalf("opening commit failed: %v", err)
	}
	bals := rt.List("inventoryBalance")
	if len(bals) != 1 || mustInt64(t, bals[0], "onHandGood") != 10 || mustInt64(t, bals[0], "availableQty") != 10 || mustInt64(t, bals[0], "movingAvgCostCents") != 8000 {
		t.Fatalf("unexpected balance after opening: %+v", bals)
	}
	sup, _ := rt.Get("party", "501")
	if mustInt64(t, sup, "apBalanceCents") != 0 {
		t.Fatalf("Invariant #6 violated: opening balance changed AP to %v", sup["apBalanceCents"])
	}
	wh, _ := rt.Get("warehouse", "201")
	if mustInt64(t, wh, "ledgerSeq") != 1 {
		t.Fatalf("expected ledgerSeq=1, got %v", wh["ledgerSeq"])
	}
}

func Test02_PeriodLockBlocksAllPostingBlocks(t *testing.T) {
	rt := mustRuntime(t)
	seedBase(t, rt, false, "2026-11-30")
	seedStock(rt, "701", "401", 10, 8000)

	rt.Seed("openingStockBatch", map[string]any{"id": "1001", "batchNo": "OB-L", "storeId": "101", "warehouseId": "201", "bizDate": "2026-11-30", "status": "draft"})
	rt.Seed("openingStockLine", map[string]any{"id": "1101", "batchId": "1001", "skuId": "401", "binCode": "DEFAULT", "qty": int64(5)})
	rt.Seed("purchaseOrder", map[string]any{"id": "2001", "poNo": "PO-L", "storeId": "101", "warehouseId": "201", "supplierId": "501", "bizDate": "2026-11-15", "status": "draft"})
	rt.Seed("purchaseLine", map[string]any{"id": "2101", "purchaseOrderId": "2001", "lineMode": "exact_sku", "skuId": "401", "orderedQty": int64(5), "receivedQty": int64(5)})
	rt.Seed("receiptBatch", map[string]any{"id": "2201", "batchNo": "RB-L", "purchaseOrderId": "2001", "storeId": "101", "warehouseId": "201", "actualArrivedQty": int64(5), "bizDate": "2026-11-20", "status": "open"})
	rt.Seed("receiptAllocation", map[string]any{"id": "2301", "receiptBatchId": "2201", "skuId": "401", "allocStatus": "good_stocked", "qty": int64(5), "stockedApplied": false})
	rt.Seed("salesOrder", map[string]any{"id": "3001", "soNo": "SO-L", "storeId": "101", "warehouseId": "201", "customerId": "502", "bizDate": "2026-11-10", "status": "draft"})
	rt.Seed("salesLine", map[string]any{"id": "3101", "salesOrderId": "3001", "skuId": "401", "qty": int64(1), "dealPriceCents": int64(20000)})
	rt.Seed("shipment", map[string]any{"id": "4001", "shipmentNo": "SHP-L", "storeId": "101", "warehouseId": "201", "bizDate": "2026-11-10", "status": "packed"})
	rt.Seed("afterSalesOrder", map[string]any{"id": "5001", "asNo": "AS-L", "storeId": "101", "warehouseId": "201", "originSalesOrderId": "3001", "afterSalesType": "refund_only_allowance", "bizDate": "2026-11-10", "goodsStatus": "requested"})
	rt.Seed("paymentVoucher", map[string]any{"id": "6001", "voucherNo": "PAY-L", "storeId": "101", "partyId": "502", "direction": "in_receipt", "amountCents": int64(1000), "bizDate": "2026-11-10", "status": "draft"})

	cases := []struct {
		name string
		run  func() error
	}{
		{"opening", func() error { _, e := rt.ExecuteAction(context.Background(), "", "/clearLedger/openingStockBatch", "1001", "commit", nil, openingcommit.Handle, "committed", "status"); return e }},
		{"purchase", func() error { _, e := rt.ExecuteAction(context.Background(), "", "/clearLedger/purchaseOrder", "2001", "confirm", nil, purchaseconfirm.Handle, "confirmed", "status"); return e }},
		{"price-patch", func() error { _, e := rt.ExecuteAction(context.Background(), "", "/clearLedger/purchaseLine", "2101", "patch-unit-price", map[string]any{"unitPriceCents": int64(9000), "bizDate": "2026-11-30"}, purchasepricepatch.Handle, "", ""); return e }},
		{"receipt", func() error { _, e := rt.ExecuteAction(context.Background(), "", "/clearLedger/receiptBatch", "2201", "allocate", nil, receiptallocate.Handle, "", ""); return e }},
		{"sales", func() error { _, e := rt.ExecuteAction(context.Background(), "", "/clearLedger/salesOrder", "3001", "confirm", nil, salesreserverel.Handle, "confirmed", "status"); return e }},
		{"shipment", func() error { _, e := rt.ExecuteAction(context.Background(), "", "/clearLedger/shipment", "4001", "dispatch", nil, shipmentdispatch.Handle, "dispatched", "status"); return e }},
		{"after-sales", func() error { _, e := rt.ExecuteAction(context.Background(), "", "/clearLedger/afterSalesOrder", "5001", "inspect-goods", nil, aftersalesinspect.Handle, "inspected", "goodsStatus"); return e }},
		{"payment", func() error { _, e := rt.ExecuteAction(context.Background(), "", "/clearLedger/paymentVoucher", "6001", "confirm", nil, paymentsettlereverse.Handle, "confirmed", "status"); return e }},
	}
	for _, tc := range cases {
		err := tc.run()
		if err == nil || !strings.Contains(err.Error(), "ERR_PERIOD_LOCKED") {
			t.Fatalf("%s expected ERR_PERIOD_LOCKED, got: %v", tc.name, err)
		}
	}
}

func Test03_PurchaseConfirmAndDelayedPricingStrategyB(t *testing.T) {
	rt := mustRuntime(t)
	seedBase(t, rt, false, "")
	seedStock(rt, "701", "401", 10, 8000)

	rt.Seed("purchaseOrder", map[string]any{"id": "2001", "poNo": "PO-001", "storeId": "101", "warehouseId": "201", "supplierId": "501", "bizDate": "2026-12-24", "status": "draft"})
	rt.Seed("purchaseLine", map[string]any{"id": "2101", "purchaseOrderId": "2001", "lineMode": "exact_sku", "skuId": "401", "orderedQty": int64(5), "receivedQty": int64(5), "unitPriceCents": nil, "costStatus": "pending"})

	// Historical sales order must stay completely untouched by Strategy B!
	rt.Seed("salesOrder", map[string]any{"id": "3099", "soNo": "SO-HIST", "storeId": "101", "warehouseId": "201", "customerId": "502", "bizDate": "2026-12-20", "status": "completed"})

	_, err := rt.ExecuteAction(context.Background(), "op-po-1", "/clearLedger/purchaseOrder", "2001", "confirm", nil, purchaseconfirm.Handle, "confirmed", "status")
	if err != nil {
		t.Fatalf("purchase confirm failed: %v", err)
	}
	bal, _ := rt.Get("inventoryBalance", "701")
	if mustInt64(t, bal, "purchaseInTransit") != 5 {
		t.Fatalf("expected purchaseInTransit=5, got %v", bal["purchaseInTransit"])
	}
	sup, _ := rt.Get("party", "501")
	if mustInt64(t, sup, "apBalanceCents") != 0 {
		t.Fatalf("expected AP=0 for unpriced PO line, got %v", sup["apBalanceCents"])
	}

	_, err = rt.ExecuteAction(context.Background(), "op-patch-1", "/clearLedger/purchaseLine", "2101", "patch-unit-price", map[string]any{"unitPriceCents": int64(9000), "bizDate": "2026-12-24"}, purchasepricepatch.Handle, "", "")
	if err != nil {
		t.Fatalf("price patch failed: %v", err)
	}
	costs := rt.List("skuCostLedger")
	if len(costs) != 1 || mustInt64(t, costs[0], "adjustmentDeltaCents") != 45000 {
		t.Fatalf("expected 1 Strategy B adjustment entry delta=45000, got %+v", costs)
	}
	hist, _ := rt.Get("salesOrder", "3099")
	if mustInt64(t, hist, "version") != 1 {
		t.Fatalf("Strategy B MUST NOT touch historical salesOrder version, got %v", hist["version"])
	}
}

func Test04_ReceiptConservationAndAntiDoubleStock_Invariant2(t *testing.T) {
	rt := mustRuntime(t)
	seedBase(t, rt, false, "")
	seedStock(rt, "701", "401", 0, 0)
	rt.Seed("purchaseOrder", map[string]any{"id": "2001", "poNo": "PO-1", "storeId": "101", "warehouseId": "201", "supplierId": "501", "bizDate": "2026-12-24"})
	// actualArrivedQty = 10; good_stocked=6 + defective=2 + overage=2 == 10 (shortage=3 excluded from arrived!)
	rt.Seed("receiptBatch", map[string]any{"id": "2201", "batchNo": "RB-001", "purchaseOrderId": "2001", "storeId": "101", "warehouseId": "201", "actualArrivedQty": int64(10), "bizDate": "2026-12-24", "status": "open"})
	rt.Seed("receiptAllocation", map[string]any{"id": "2301", "receiptBatchId": "2201", "skuId": "401", "allocStatus": "good_stocked", "qty": int64(6), "unitCostCents": int64(8000), "stockedApplied": false})
	rt.Seed("receiptAllocation", map[string]any{"id": "2302", "receiptBatchId": "2201", "skuId": "401", "allocStatus": "defective", "qty": int64(2), "unitCostCents": int64(8000), "stockedApplied": false})
	rt.Seed("receiptAllocation", map[string]any{"id": "2303", "receiptBatchId": "2201", "skuId": "401", "allocStatus": "overage", "qty": int64(2), "stockedApplied": false})
	rt.Seed("receiptAllocation", map[string]any{"id": "2304", "receiptBatchId": "2201", "skuId": "401", "allocStatus": "shortage", "qty": int64(3), "stockedApplied": false})

	_, err := rt.ExecuteAction(context.Background(), "op-rb-1", "/clearLedger/receiptBatch", "2201", "allocate", nil, receiptallocate.Handle, "", "")
	if err != nil {
		t.Fatalf("first allocate failed: %v", err)
	}
	bal, _ := rt.Get("inventoryBalance", "701")
	if mustInt64(t, bal, "onHandGood") != 6 || mustInt64(t, bal, "defectiveQty") != 2 {
		t.Fatalf("unexpected stock after allocate: %+v", bal)
	}

	// Second call (close-batch) must NOT double-stock already applied lines!
	_, err = rt.ExecuteAction(context.Background(), "op-rb-2", "/clearLedger/receiptBatch", "2201", "close-batch", nil, receiptallocate.Handle, "closed", "status")
	if err != nil {
		t.Fatalf("close-batch failed: %v", err)
	}
	bal, _ = rt.Get("inventoryBalance", "701")
	if mustInt64(t, bal, "onHandGood") != 6 || mustInt64(t, bal, "defectiveQty") != 2 {
		t.Fatalf("double-stocking detected! %+v", bal)
	}

	// Over-allocation must reject with ERR_OVER_ALLOCATION
	rt.Seed("receiptBatch", map[string]any{"id": "2202", "batchNo": "RB-BAD", "purchaseOrderId": "2001", "storeId": "101", "warehouseId": "201", "actualArrivedQty": int64(5), "bizDate": "2026-12-24", "status": "open"})
	rt.Seed("receiptAllocation", map[string]any{"id": "2310", "receiptBatchId": "2202", "skuId": "401", "allocStatus": "good_stocked", "qty": int64(6), "stockedApplied": false})
	_, err = rt.ExecuteAction(context.Background(), "", "/clearLedger/receiptBatch", "2202", "allocate", nil, receiptallocate.Handle, "", "")
	if err == nil || !strings.Contains(err.Error(), "ERR_OVER_ALLOCATION") {
		t.Fatalf("expected ERR_OVER_ALLOCATION, got %v", err)
	}
}

func Test05_SalesPreviewRetailIsolationAndDiscountRemainder(t *testing.T) {
	rt := mustRuntime(t)
	seedBase(t, rt, false, "")
	seedStock(rt, "701", "401", 10, 8000)
	seedStock(rt, "702", "402", 10, 8000)

	// Retail customer must get 20000 (retail), NEVER 12000/10000 (wholesale) or 8000 (cost).
	rt.Seed("salesOrder", map[string]any{"id": "3001", "soNo": "SO-RET", "storeId": "101", "warehouseId": "201", "customerId": "502", "headerDiscountCents": int64(100), "bizDate": "2026-12-24", "status": "draft"})
	rt.Seed("salesLine", map[string]any{"id": "3101", "salesOrderId": "3001", "skuId": "401", "qty": int64(1), "dealPriceCents": int64(0)})
	rt.Seed("salesLine", map[string]any{"id": "3102", "salesOrderId": "3001", "skuId": "401", "qty": int64(1), "dealPriceCents": int64(0)})
	rt.Seed("salesLine", map[string]any{"id": "3103", "salesOrderId": "3001", "skuId": "401", "qty": int64(1), "dealPriceCents": int64(0)})

	rcpt, err := rt.ExecuteAction(context.Background(), "", "/clearLedger/salesOrder", "3001", "preview-quote", nil, salespreviewquote.Handle, "", "")
	if err != nil {
		t.Fatalf("preview-quote failed: %v", err)
	}
	if rcpt.Result["customerClass"] != "retail" || mustInt64(t, rcpt.Result, "grossCents") != 60000 || mustInt64(t, rcpt.Result, "netCents") != 59900 {
		t.Fatalf("unexpected retail quote: %+v", rcpt.Result)
	}
	lines := rcpt.Result["lines"].([]map[string]any)
	var sumDisc int64
	for _, l := range lines {
		sumDisc += mustInt64(t, l, "allocatedDiscount")
	}
	if sumDisc != 100 || mustInt64(t, lines[0], "allocatedDiscount") != 34 || mustInt64(t, lines[1], "allocatedDiscount") != 33 {
		t.Fatalf("expected remainder (34,33,33), got %+v", lines)
	}

	// Zero-denominator guard: all-gift order with non-zero discount must reject!
	rt.Seed("salesOrder", map[string]any{"id": "3002", "soNo": "SO-GIFT", "storeId": "101", "warehouseId": "201", "customerId": "502", "headerDiscountCents": int64(10), "bizDate": "2026-12-24", "status": "draft"})
	rt.Seed("salesLine", map[string]any{"id": "3109", "salesOrderId": "3002", "skuId": "401", "qty": int64(1), "isGift": true})
	_, err = rt.ExecuteAction(context.Background(), "", "/clearLedger/salesOrder", "3002", "preview-quote", nil, salespreviewquote.Handle, "", "")
	if err == nil || !strings.Contains(err.Error(), "ERR_INVALID_INPUT") {
		t.Fatalf("expected zero-denom discount error, got %v", err)
	}
}

func Test06_NegativeStockStrictAndAllowMode_Invariant1(t *testing.T) {
	// Strict block
	rt := mustRuntime(t)
	seedBase(t, rt, false, "")
	seedStock(rt, "701", "401", 2, 8000)
	rt.Seed("salesOrder", map[string]any{"id": "3001", "soNo": "SO-NEG", "storeId": "101", "warehouseId": "201", "customerId": "502", "bizDate": "2026-12-24", "status": "draft"})
	rt.Seed("salesLine", map[string]any{"id": "3101", "salesOrderId": "3001", "skuId": "401", "qty": int64(5), "dealPriceCents": int64(20000)})

	_, err := rt.ExecuteAction(context.Background(), "", "/clearLedger/salesOrder", "3001", "confirm", nil, salesreserverel.Handle, "confirmed", "status")
	if err == nil || !strings.Contains(err.Error(), "ERR_NEGATIVE_STOCK_BLOCKED") {
		t.Fatalf("expected ERR_NEGATIVE_STOCK_BLOCKED, got %v", err)
	}

	// Allow negative stock mode
	rt2 := mustRuntime(t)
	seedBase(t, rt2, true, "")
	seedStock(rt2, "701", "401", 2, 8000)
	rt2.Seed("salesOrder", map[string]any{"id": "3001", "soNo": "SO-NEG", "storeId": "101", "warehouseId": "201", "customerId": "502", "bizDate": "2026-12-24", "status": "draft"})
	rt2.Seed("salesLine", map[string]any{"id": "3101", "salesOrderId": "3001", "skuId": "401", "qty": int64(5), "dealPriceCents": int64(20000)})

	_, err = rt2.ExecuteAction(context.Background(), "op-neg-ok", "/clearLedger/salesOrder", "3001", "confirm", nil, salesreserverel.Handle, "confirmed", "status")
	if err != nil {
		t.Fatalf("allow-negative confirm failed: %v", err)
	}
	bal, _ := rt2.Get("inventoryBalance", "701")
	if mustInt64(t, bal, "availableQty") != 0 || mustInt64(t, bal, "negativeDebtQty") != 3 || bal["status"] != "negative_debt" {
		t.Fatalf("Invariant #1 negative debt mismatch: %+v", bal)
	}
}

func Test07_ParkCancelZeroStockAndConfirmedCancelReleases(t *testing.T) {
	rt := mustRuntime(t)
	seedBase(t, rt, false, "")
	seedStock(rt, "701", "401", 10, 8000)

	// Parked cancel touches ZERO stock.
	rt.Seed("salesOrder", map[string]any{"id": "3001", "soNo": "SO-PARK", "storeId": "101", "warehouseId": "201", "customerId": "502", "bizDate": "2026-12-24", "status": "parked"})
	rt.Seed("salesLine", map[string]any{"id": "3101", "salesOrderId": "3001", "skuId": "401", "qty": int64(3), "dealPriceCents": int64(20000)})
	rcpt, err := rt.ExecuteAction(context.Background(), "", "/clearLedger/salesOrder", "3001", "cancel", nil, salesreserverel.Handle, "cancelled", "status")
	if err != nil || rcpt.Mutations != 0 {
		t.Fatalf("parked cancel must emit 0 mutations, got rcpt=%+v err=%v", rcpt, err)
	}

	// Confirmed order -> cancel releases reservedQty and AR balance.
	rt.Seed("salesOrder", map[string]any{"id": "3002", "soNo": "SO-REL", "storeId": "101", "warehouseId": "201", "customerId": "502", "bizDate": "2026-12-24", "status": "draft"})
	rt.Seed("salesLine", map[string]any{"id": "3102", "salesOrderId": "3002", "skuId": "401", "qty": int64(4), "dealPriceCents": int64(10000)})
	if _, err := rt.ExecuteAction(context.Background(), "op-c1", "/clearLedger/salesOrder", "3002", "confirm", nil, salesreserverel.Handle, "confirmed", "status"); err != nil {
		t.Fatalf("confirm failed: %v", err)
	}
	if _, err := rt.ExecuteAction(context.Background(), "op-c2", "/clearLedger/salesOrder", "3002", "cancel", nil, salesreserverel.Handle, "cancelled", "status"); err != nil {
		t.Fatalf("cancel failed: %v", err)
	}
	bal, _ := rt.Get("inventoryBalance", "701")
	if mustInt64(t, bal, "reservedQty") != 0 || mustInt64(t, bal, "availableQty") != 10 {
		t.Fatalf("reservation not released: %+v", bal)
	}
	cust, _ := rt.Get("party", "502")
	if mustInt64(t, cust, "arBalanceCents") != 0 {
		t.Fatalf("AR not released: %+v", cust)
	}
}

func Test08_ShipmentSplitMergeAndPrintSnapshot_Invariant4(t *testing.T) {
	rt := mustRuntime(t)
	seedBase(t, rt, false, "")
	seedStock(rt, "701", "401", 10, 8000)

	rt.Seed("salesOrder", map[string]any{"id": "3001", "soNo": "SO-1", "storeId": "101", "warehouseId": "201", "customerId": "502", "bizDate": "2026-12-24", "status": "draft"})
	rt.Seed("salesLine", map[string]any{"id": "3101", "salesOrderId": "3001", "skuId": "401", "qty": int64(4), "dealPriceCents": int64(20000)})
	rt.Seed("salesOrder", map[string]any{"id": "3002", "soNo": "SO-2", "storeId": "101", "warehouseId": "201", "customerId": "502", "bizDate": "2026-12-24", "status": "draft"})
	rt.Seed("salesLine", map[string]any{"id": "3102", "salesOrderId": "3002", "skuId": "401", "qty": int64(2), "dealPriceCents": int64(20000)})

	_, _ = rt.ExecuteAction(context.Background(), "op-s1", "/clearLedger/salesOrder", "3001", "confirm", nil, salesreserverel.Handle, "confirmed", "status")
	_, _ = rt.ExecuteAction(context.Background(), "op-s2", "/clearLedger/salesOrder", "3002", "confirm", nil, salesreserverel.Handle, "confirmed", "status")

	// Merge-pack shipment #1: 2 from SO-1 (partial) + 2 from SO-2 (full shipped).
	rt.Seed("shipment", map[string]any{"id": "4001", "shipmentNo": "SHP-1", "storeId": "101", "warehouseId": "201", "carrier": "SF", "trackingNo": "SF1001", "bizDate": "2026-12-24", "status": "packed"})
	rt.Seed("shipmentItem", map[string]any{"id": "4101", "shipmentId": "4001", "salesLineId": "3101", "qty": int64(2)})
	rt.Seed("shipmentItem", map[string]any{"id": "4102", "shipmentId": "4001", "salesLineId": "3102", "qty": int64(2)})

	if _, err := rt.ExecuteAction(context.Background(), "op-d1", "/clearLedger/shipment", "4001", "dispatch", nil, shipmentdispatch.Handle, "dispatched", "status"); err != nil {
		t.Fatalf("dispatch 1 failed: %v", err)
	}
	so1, _ := rt.Get("salesOrder", "3001")
	so2, _ := rt.Get("salesOrder", "3002")
	if so1["status"] != "partial_shipped" || so2["status"] != "shipped" {
		t.Fatalf("expected partial_shipped/shipped, got %v / %v", so1["status"], so2["status"])
	}
	snaps := rt.List("printSnapshot")
	if len(snaps) != 1 || snaps[0]["snapshotNo"] != "PRT-SHP-1" {
		t.Fatalf("expected immutable printSnapshot PRT-SHP-1, got %+v", snaps)
	}

	// Replaying op-d1 (reprint retry) returns cached receipt with ZERO extra stock deduction!
	if _, err := rt.ExecuteAction(context.Background(), "op-d1", "/clearLedger/shipment", "4001", "dispatch", nil, shipmentdispatch.Handle, "dispatched", "status"); err != nil {
		t.Fatalf("idempotent replay failed: %v", err)
	}
	bal, _ := rt.Get("inventoryBalance", "701")
	if mustInt64(t, bal, "onHandGood") != 6 {
		t.Fatalf("expected onHandGood=6 (no double deduction), got %v", bal["onHandGood"])
	}
}

func Test09_AfterSalesReturnRefundCapExchangeAndRefundOnly_Invariants4And5(t *testing.T) {
	rt := mustRuntime(t)
	seedBase(t, rt, false, "")
	seedStock(rt, "701", "401", 10, 8000)
	seedStock(rt, "702", "402", 5, 8000)

	rt.Seed("salesOrder", map[string]any{"id": "3001", "soNo": "SO-1", "storeId": "101", "warehouseId": "201", "customerId": "502", "headerDiscountCents": int64(2000), "bizDate": "2026-12-24", "status": "draft"})
	rt.Seed("salesLine", map[string]any{"id": "3101", "salesOrderId": "3001", "skuId": "401", "qty": int64(2), "dealPriceCents": int64(10000)})
	_, _ = rt.ExecuteAction(context.Background(), "op-as-s1", "/clearLedger/salesOrder", "3001", "confirm", nil, salesreserverel.Handle, "confirmed", "status")
	rt.Seed("shipment", map[string]any{"id": "4001", "shipmentNo": "SHP-1", "storeId": "101", "warehouseId": "201", "bizDate": "2026-12-24", "status": "packed"})
	rt.Seed("shipmentItem", map[string]any{"id": "4101", "shipmentId": "4001", "salesLineId": "3101", "qty": int64(2)})
	_, _ = rt.ExecuteAction(context.Background(), "op-as-d1", "/clearLedger/shipment", "4001", "dispatch", nil, shipmentdispatch.Handle, "dispatched", "status")

	// Refund exceeding allocated net (18000/2 = 9000 per unit) MUST be rejected!
	rt.Seed("afterSalesOrder", map[string]any{"id": "5001", "asNo": "AS-CAP", "storeId": "101", "warehouseId": "201", "originSalesOrderId": "3001", "afterSalesType": "return_goods", "bizDate": "2026-12-24", "goodsStatus": "awaiting_return"})
	rt.Seed("afterSaleLine", map[string]any{"id": "5101", "afterSalesOrderId": "5001", "direction": "return_in", "originSalesLineId": "3101", "skuId": "401", "qty": int64(1), "unitRefundCents": int64(10000), "inspectCondition": "good"})
	_, err := rt.ExecuteAction(context.Background(), "", "/clearLedger/afterSalesOrder", "5001", "inspect-goods", nil, aftersalesinspect.Handle, "inspected", "goodsStatus")
	if err == nil || !strings.Contains(err.Error(), "ERR_REFUND_EXCEEDS_NET") {
		t.Fatalf("expected ERR_REFUND_EXCEEDS_NET, got %v", err)
	}

	// Same-price exchange: return 1 SKU-401 @ 9000, exchange out 1 SKU-402 @ 9000 -> refundDue = 0!
	rt.Seed("afterSalesOrder", map[string]any{"id": "5002", "asNo": "AS-EX", "storeId": "101", "warehouseId": "201", "originSalesOrderId": "3001", "afterSalesType": "exchange", "bizDate": "2026-12-24", "goodsStatus": "awaiting_return"})
	rt.Seed("afterSaleLine", map[string]any{"id": "5102", "afterSalesOrderId": "5002", "direction": "return_in", "originSalesLineId": "3101", "skuId": "401", "qty": int64(1), "unitRefundCents": int64(9000), "inspectCondition": "good"})
	rt.Seed("afterSaleLine", map[string]any{"id": "5103", "afterSalesOrderId": "5002", "direction": "exchange_out", "skuId": "402", "qty": int64(1), "unitRefundCents": int64(9000), "inspectCondition": "pending"})
	rcpt, err := rt.ExecuteAction(context.Background(), "op-ex", "/clearLedger/afterSalesOrder", "5002", "inspect-goods", nil, aftersalesinspect.Handle, "inspected", "goodsStatus")
	if err != nil {
		t.Fatalf("exchange inspect failed: %v", err)
	}
	if mustInt64(t, rcpt.Result, "internalOffsetCents") != 9000 || mustInt64(t, rcpt.Result, "refundDueCents") != 0 {
		t.Fatalf("Invariant #5 violated: %+v", rcpt.Result)
	}

	// Refund-only allowance touches ZERO inventory!
	balBefore, _ := rt.Get("inventoryBalance", "701")
	rt.Seed("afterSalesOrder", map[string]any{"id": "5003", "asNo": "AS-RO", "storeId": "101", "warehouseId": "201", "originSalesOrderId": "3001", "afterSalesType": "refund_only_allowance", "bizDate": "2026-12-24", "goodsStatus": "requested", "refundDueCents": int64(1000)})
	if _, err := rt.ExecuteAction(context.Background(), "op-ro", "/clearLedger/afterSalesOrder", "5003", "inspect-goods", nil, aftersalesinspect.Handle, "inspected", "goodsStatus"); err != nil {
		t.Fatalf("refund-only failed: %v", err)
	}
	balAfter, _ := rt.Get("inventoryBalance", "701")
	if mustInt64(t, balAfter, "version") != mustInt64(t, balBefore, "version") {
		t.Fatalf("refund-only must NOT mutate inventoryBalance!")
	}
}

func Test10_PaymentSettleDuplicateRefundBlockAndReverseZeroDelete(t *testing.T) {
	rt := mustRuntime(t)
	seedBase(t, rt, false, "")
	seedStock(rt, "701", "401", 10, 8000)
	rt.Seed("salesOrder", map[string]any{"id": "3001", "soNo": "SO-1", "storeId": "101", "warehouseId": "201", "customerId": "502", "grossAmountCents": int64(20000), "headerDiscountCents": int64(0), "settledCents": int64(0), "bizDate": "2026-12-24", "status": "confirmed"})
	rt.Seed("party", map[string]any{"id": "502", "partyCode": "PTY-RET", "partyType": "customer", "name": "林小姐", "priceTier": "retail", "arBalanceCents": int64(20000), "apBalanceCents": int64(0)})
	rt.Seed("paymentVoucher", map[string]any{"id": "6001", "voucherNo": "PAY-1", "storeId": "101", "partyId": "502", "direction": "in_receipt", "channel": "wechat", "amountCents": int64(20000), "bizDate": "2026-12-24", "status": "draft"})
	rt.Seed("arApSettlement", map[string]any{"id": "6101", "settlementNo": "STL-1", "voucherId": "6001", "targetType": "sales_order", "salesOrderId": "3001", "settledCents": int64(15000), "applied": false, "isReversal": false, "bizDate": "2026-12-24"})

	if _, err := rt.ExecuteAction(context.Background(), "op-p1", "/clearLedger/paymentVoucher", "6001", "confirm", nil, paymentsettlereverse.Handle, "confirmed", "status"); err != nil {
		t.Fatalf("payment confirm failed: %v", err)
	}
	bal, _ := rt.Get("inventoryBalance", "701")
	if mustInt64(t, bal, "version") != 1 {
		t.Fatalf("Invariant #4 violated: payment mutated inventoryBalance!")
	}
	so, _ := rt.Get("salesOrder", "3001")
	if mustInt64(t, so, "settledCents") != 15000 {
		t.Fatalf("expected settledCents=15000, got %v", so["settledCents"])
	}

	// Duplicate refund block
	rt.Seed("afterSalesOrder", map[string]any{"id": "5001", "asNo": "AS-R", "storeId": "101", "warehouseId": "201", "originSalesOrderId": "3001", "afterSalesType": "return_goods", "bizDate": "2026-12-24", "goodsStatus": "inspected", "financeStatus": "partial_settled", "refundDueCents": int64(5000), "refundPaidCents": int64(3000)})
	rt.Seed("paymentVoucher", map[string]any{"id": "6002", "voucherNo": "PAY-DUP", "storeId": "101", "partyId": "502", "direction": "refund_out", "channel": "wechat", "amountCents": int64(3000), "bizDate": "2026-12-24", "status": "draft"})
	rt.Seed("arApSettlement", map[string]any{"id": "6102", "settlementNo": "STL-DUP", "voucherId": "6002", "targetType": "after_sales", "afterSalesOrderId": "5001", "settledCents": int64(3000), "applied": false, "isReversal": false, "bizDate": "2026-12-24"})
	_, err := rt.ExecuteAction(context.Background(), "", "/clearLedger/paymentVoucher", "6002", "confirm", nil, paymentsettlereverse.Handle, "confirmed", "status")
	if err == nil || !strings.Contains(err.Error(), "ERR_DUPLICATE_REFUND") {
		t.Fatalf("expected ERR_DUPLICATE_REFUND, got %v", err)
	}

	// Reverse appends mirror negative row (zero delete) and restores salesOrder.settledCents == 0.
	if _, err := rt.ExecuteAction(context.Background(), "op-rev", "/clearLedger/paymentVoucher", "6001", "reverse", nil, paymentsettlereverse.Handle, "reversed", "status"); err != nil {
		t.Fatalf("payment reverse failed: %v", err)
	}
	so, _ = rt.Get("salesOrder", "3001")
	cust, _ := rt.Get("party", "502")
	if mustInt64(t, so, "settledCents") != 0 || mustInt64(t, cust, "arBalanceCents") != 20000 {
		t.Fatalf("reverse did not restore balances: so=%+v cust=%+v", so, cust)
	}
	revFound := false
	for _, s := range rt.List("arApSettlement") {
		if s["isReversal"] == true && mustInt64(t, s, "settledCents") == -15000 {
			revFound = true
		}
	}
	if !revFound {
		t.Fatal("expected mirror negative reversal row in arApSettlement")
	}
}

func Test11_OptimisticLockRollbackAndIdempotencyConflict(t *testing.T) {
	rt := mustRuntime(t)
	seedBase(t, rt, false, "")
	seedStock(rt, "701", "401", 10, 8000)
	rt.Seed("openingStockBatch", map[string]any{"id": "1001", "batchNo": "OB-RACE", "storeId": "101", "warehouseId": "201", "bizDate": "2026-12-24", "status": "draft"})
	rt.Seed("openingStockLine", map[string]any{"id": "1101", "batchId": "1001", "skuId": "401", "binCode": "DEFAULT", "qty": int64(5)})

	// Concurrent version bump during block execution causes atomic rollback.
	raceWrap := func(ctx context.Context, in, out map[string]any) error {
		if err := openingcommit.Handle(ctx, in, out); err != nil {
			return err
		}
		rt.UpdateVersion("warehouse", "201")
		return nil
	}
	_, err := rt.ExecuteAction(context.Background(), "", "/clearLedger/openingStockBatch", "1001", "commit", nil, raceWrap, "committed", "status")
	if err == nil || !strings.Contains(err.Error(), "ERR_VERSION_CONFLICT") {
		t.Fatalf("expected ERR_VERSION_CONFLICT, got %v", err)
	}
	if len(rt.List("inventoryLedger")) != 0 {
		t.Fatal("atomic rollback violated: inventoryLedger row persisted after version conflict")
	}

	// Idempotency replay & conflicting payload rejection
	if _, err := rt.ExecuteAction(context.Background(), "op-idem", "/clearLedger/openingStockBatch", "1001", "commit", nil, openingcommit.Handle, "committed", "status"); err != nil {
		t.Fatalf("first commit failed: %v", err)
	}
	if _, err := rt.ExecuteAction(context.Background(), "op-idem", "/clearLedger/openingStockBatch", "1001", "commit", nil, openingcommit.Handle, "committed", "status"); err != nil {
		t.Fatalf("idempotent replay failed: %v", err)
	}
	_, err = rt.ExecuteAction(context.Background(), "op-idem", "/clearLedger/openingStockBatch", "1001", "commit", map[string]any{"tamper": true}, openingcommit.Handle, "committed", "status")
	if err == nil || !strings.Contains(err.Error(), "ERR_IDEMPOTENCY_CONFLICT") {
		t.Fatalf("expected ERR_IDEMPOTENCY_CONFLICT, got %v", err)
	}
}

func Test12_InventoryMatrixAndLedgerHealthAuditWithin16KiB(t *testing.T) {
	rt := mustRuntime(t)
	seedBase(t, rt, true, "")
	seedStock(rt, "701", "401", 10, 8000)
	seedStock(rt, "702", "402", 0, 0)
	rt.Seed("receiptBatch", map[string]any{"id": "2201", "batchNo": "RB-1", "purchaseOrderId": "2001", "storeId": "101", "warehouseId": "201", "actualArrivedQty": int64(5), "bizDate": "2026-12-24", "status": "open"})
	rt.Seed("afterSalesOrder", map[string]any{"id": "5001", "asNo": "AS-1", "storeId": "101", "warehouseId": "201", "originSalesOrderId": "3001", "afterSalesType": "return_goods", "bizDate": "2026-12-24", "goodsStatus": "awaiting_return"})

	mRcpt, err := rt.ExecuteAction(context.Background(), "", "/clearLedger/inventoryBalance", "701", "inspect-matrix", nil, inventorymatrix.Handle, "", "")
	if err != nil {
		t.Fatalf("inspect-matrix failed: %v", err)
	}
	if mustInt64(t, mRcpt.Result, "cellCount") != 2 {
		t.Fatalf("expected 2 cells in SPU matrix, got %+v", mRcpt.Result)
	}
	mb, _ := json.Marshal(mRcpt.Result)
	if len(mb) > 16*1024 {
		t.Fatalf("matrix result exceeds 16 KiB: %d", len(mb))
	}

	hRcpt, err := rt.ExecuteAction(context.Background(), "", "app", "", "audit-ledger-health", nil, ledgerhealthaudit.Handle, "", "")
	if err != nil {
		t.Fatalf("audit-ledger-health failed: %v", err)
	}
	if mustInt64(t, hRcpt.Result, "openReceiptBatches") != 1 || mustInt64(t, hRcpt.Result, "pendingAfterSales") != 1 {
		t.Fatalf("unexpected health audit summary: %+v", hRcpt.Result)
	}
}

func Test13_BatchLimitExceededRejected(t *testing.T) {
	rt := mustRuntime(t)
	seedBase(t, rt, false, "")
	rt.Seed("openingStockBatch", map[string]any{"id": "1001", "batchNo": "OB-50", "storeId": "101", "warehouseId": "201", "bizDate": "2026-12-24", "status": "draft"})
	for i := 1; i <= 50; i++ {
		rt.Seed("openingStockLine", map[string]any{"batchId": "1001", "skuId": "401", "binCode": "DEFAULT", "qty": int64(1)})
	}
	if _, err := rt.ExecuteAction(context.Background(), "op-ob-50", "/clearLedger/openingStockBatch", "1001", "commit", nil, openingcommit.Handle, "committed", "status"); err != nil {
		t.Fatalf("expected 50-line opening batch to succeed under batch budget, got: %v", err)
	}
	bals := rt.List("inventoryBalance")
	if len(bals) != 1 || mustInt64(t, bals[0], "onHandGood") != 50 {
		t.Fatalf("expected onHandGood=50 after 50-line batch, got %+v", bals)
	}

	rt.Seed("openingStockBatch", map[string]any{"id": "1002", "batchNo": "OB-51", "storeId": "101", "warehouseId": "201", "bizDate": "2026-12-24", "status": "draft"})
	for i := 1; i <= 51; i++ {
		rt.Seed("openingStockLine", map[string]any{"batchId": "1002", "skuId": "401", "binCode": "DEFAULT", "qty": int64(1)})
	}
	_, err := rt.ExecuteAction(context.Background(), "", "/clearLedger/openingStockBatch", "1002", "commit", nil, openingcommit.Handle, "committed", "status")
	var bErr *engine.BusinessError
	if !errors.As(err, &bErr) || bErr.BusinessCode != "ERR_BATCH_LIMIT_EXCEEDED" {
		t.Fatalf("expected BusinessError ERR_BATCH_LIMIT_EXCEEDED, got %T (%v)", err, err)
	}
}

func Test14_ShipmentSplitPackAndOvershipRejected(t *testing.T) {
	rt := mustRuntime(t)
	seedBase(t, rt, false, "")
	seedStock(rt, "701", "401", 10, 8000)

	rt.Seed("salesOrder", map[string]any{"id": "3001", "soNo": "SO-SP", "storeId": "101", "warehouseId": "201", "customerId": "502", "bizDate": "2026-12-24", "status": "draft"})
	rt.Seed("salesLine", map[string]any{"id": "3101", "salesOrderId": "3001", "skuId": "401", "qty": int64(5), "dealPriceCents": int64(20000)})
	if _, err := rt.ExecuteAction(context.Background(), "op-sp-c", "/clearLedger/salesOrder", "3001", "confirm", nil, salesreserverel.Handle, "confirmed", "status"); err != nil {
		t.Fatalf("confirm failed: %v", err)
	}

	rt.Seed("shipment", map[string]any{"id": "4001", "shipmentNo": "SHP-SP-1", "storeId": "101", "warehouseId": "201", "bizDate": "2026-12-24", "status": "packed"})
	rt.Seed("shipmentItem", map[string]any{"id": "4101", "shipmentId": "4001", "salesLineId": "3101", "qty": int64(2)})
	if _, err := rt.ExecuteAction(context.Background(), "op-sp-1", "/clearLedger/shipment", "4001", "dispatch", nil, shipmentdispatch.Handle, "dispatched", "status"); err != nil {
		t.Fatalf("dispatch 1 failed: %v", err)
	}
	so, _ := rt.Get("salesOrder", "3001")
	if so["status"] != "partial_shipped" {
		t.Fatalf("expected partial_shipped after first pack, got %v", so["status"])
	}

	rt.Seed("shipment", map[string]any{"id": "4002", "shipmentNo": "SHP-SP-OV", "storeId": "101", "warehouseId": "201", "bizDate": "2026-12-24", "status": "packed"})
	rt.Seed("shipmentItem", map[string]any{"id": "4102", "shipmentId": "4002", "salesLineId": "3101", "qty": int64(4)})
	_, err := rt.ExecuteAction(context.Background(), "", "/clearLedger/shipment", "4002", "dispatch", nil, shipmentdispatch.Handle, "dispatched", "status")
	if err == nil || !strings.Contains(err.Error(), "ERR_OVER_ALLOCATION") {
		t.Fatalf("expected ERR_OVER_ALLOCATION on overship, got %v", err)
	}

	rt.Seed("shipment", map[string]any{"id": "4003", "shipmentNo": "SHP-SP-2", "storeId": "101", "warehouseId": "201", "bizDate": "2026-12-24", "status": "packed"})
	rt.Seed("shipmentItem", map[string]any{"id": "4103", "shipmentId": "4003", "salesLineId": "3101", "qty": int64(3)})
	if _, err := rt.ExecuteAction(context.Background(), "op-sp-2", "/clearLedger/shipment", "4003", "dispatch", nil, shipmentdispatch.Handle, "dispatched", "status"); err != nil {
		t.Fatalf("dispatch 2 failed: %v", err)
	}
	so, _ = rt.Get("salesOrder", "3001")
	if so["status"] != "shipped" {
		t.Fatalf("expected shipped after second pack, got %v", so["status"])
	}
}

func Test15_AfterSalesDefectiveRoutingAndOverReturnRejected(t *testing.T) {
	rt := mustRuntime(t)
	seedBase(t, rt, false, "")
	seedStock(rt, "701", "401", 10, 8000)

	rt.Seed("salesOrder", map[string]any{"id": "3001", "soNo": "SO-DF", "storeId": "101", "warehouseId": "201", "customerId": "502", "bizDate": "2026-12-24", "status": "draft"})
	rt.Seed("salesLine", map[string]any{"id": "3101", "salesOrderId": "3001", "skuId": "401", "qty": int64(3), "dealPriceCents": int64(10000)})
	_, _ = rt.ExecuteAction(context.Background(), "op-df-c", "/clearLedger/salesOrder", "3001", "confirm", nil, salesreserverel.Handle, "confirmed", "status")
	rt.Seed("shipment", map[string]any{"id": "4001", "shipmentNo": "SHP-DF", "storeId": "101", "warehouseId": "201", "bizDate": "2026-12-24", "status": "packed"})
	rt.Seed("shipmentItem", map[string]any{"id": "4101", "shipmentId": "4001", "salesLineId": "3101", "qty": int64(2)})
	_, _ = rt.ExecuteAction(context.Background(), "op-df-d", "/clearLedger/shipment", "4001", "dispatch", nil, shipmentdispatch.Handle, "dispatched", "status")

	rt.Seed("afterSalesOrder", map[string]any{"id": "5001", "asNo": "AS-OV", "storeId": "101", "warehouseId": "201", "originSalesOrderId": "3001", "afterSalesType": "return_goods", "bizDate": "2026-12-24", "goodsStatus": "awaiting_return"})
	rt.Seed("afterSaleLine", map[string]any{"id": "5101", "afterSalesOrderId": "5001", "direction": "return_in", "originSalesLineId": "3101", "skuId": "401", "qty": int64(3), "unitRefundCents": int64(10000), "inspectCondition": "good"})
	_, err := rt.ExecuteAction(context.Background(), "", "/clearLedger/afterSalesOrder", "5001", "inspect-goods", nil, aftersalesinspect.Handle, "inspected", "goodsStatus")
	if err == nil || !strings.Contains(err.Error(), "ERR_OVER_ALLOCATION") {
		t.Fatalf("expected ERR_OVER_ALLOCATION on over-return, got %v", err)
	}

	rt.Seed("afterSalesOrder", map[string]any{"id": "5002", "asNo": "AS-DEF", "storeId": "101", "warehouseId": "201", "originSalesOrderId": "3001", "afterSalesType": "return_goods", "bizDate": "2026-12-24", "goodsStatus": "awaiting_return"})
	rt.Seed("afterSaleLine", map[string]any{"id": "5102", "afterSalesOrderId": "5002", "direction": "return_in", "originSalesLineId": "3101", "skuId": "401", "qty": int64(1), "unitRefundCents": int64(10000), "inspectCondition": "defective"})
	if _, err := rt.ExecuteAction(context.Background(), "op-df-i", "/clearLedger/afterSalesOrder", "5002", "inspect-goods", nil, aftersalesinspect.Handle, "inspected", "goodsStatus"); err != nil {
		t.Fatalf("defective return inspect failed: %v", err)
	}
	bal, _ := rt.Get("inventoryBalance", "701")
	if mustInt64(t, bal, "onHandGood") != 8 || mustInt64(t, bal, "defectiveQty") != 1 {
		t.Fatalf("defective routing mismatch: %+v", bal)
	}
}

func Test16_WholesalePackTierAndMemoryPricePriority(t *testing.T) {
	rt := mustRuntime(t)
	seedBase(t, rt, false, "")
	seedStock(rt, "701", "401", 20, 8000)

	rt.Seed("salesOrder", map[string]any{"id": "3001", "soNo": "SO-W1", "storeId": "101", "warehouseId": "201", "customerId": "503", "bizDate": "2026-12-24", "status": "draft"})
	rt.Seed("salesLine", map[string]any{"id": "3101", "salesOrderId": "3001", "skuId": "401", "qty": int64(3)})
	r1, err := rt.ExecuteAction(context.Background(), "", "/clearLedger/salesOrder", "3001", "preview-quote", nil, salespreviewquote.Handle, "", "")
	if err != nil {
		t.Fatalf("w1 preview failed: %v", err)
	}
	l1 := r1.Result["lines"].([]map[string]any)[0]
	if mustInt64(t, l1, "recommendedPrice") != 12000 || l1["priceSource"] != "wholesale_single" {
		t.Fatalf("expected wholesale_single 12000, got %+v", l1)
	}

	rt.Seed("salesOrder", map[string]any{"id": "3002", "soNo": "SO-W2", "storeId": "101", "warehouseId": "201", "customerId": "503", "bizDate": "2026-12-24", "status": "draft"})
	rt.Seed("salesLine", map[string]any{"id": "3102", "salesOrderId": "3002", "skuId": "401", "qty": int64(6)})
	r2, err := rt.ExecuteAction(context.Background(), "", "/clearLedger/salesOrder", "3002", "preview-quote", nil, salespreviewquote.Handle, "", "")
	if err != nil {
		t.Fatalf("w2 preview failed: %v", err)
	}
	l2 := r2.Result["lines"].([]map[string]any)[0]
	if mustInt64(t, l2, "recommendedPrice") != 10000 || l2["priceSource"] != "wholesale_pack" {
		t.Fatalf("expected wholesale_pack 10000, got %+v", l2)
	}

	rt.Seed("partyPriceMemory", map[string]any{"id": "801", "memoryKey": "503|401", "partyId": "503", "skuId": "401", "lastUnitPriceCents": int64(11500)})
	r3, err := rt.ExecuteAction(context.Background(), "", "/clearLedger/salesOrder", "3002", "preview-quote", nil, salespreviewquote.Handle, "", "")
	if err != nil {
		t.Fatalf("w3 preview failed: %v", err)
	}
	l3 := r3.Result["lines"].([]map[string]any)[0]
	if mustInt64(t, l3, "recommendedPrice") != 11500 || l3["priceSource"] != "party_memory" {
		t.Fatalf("expected party_memory 11500, got %+v", l3)
	}
}

func Test17_ReceiptCloseBatchRejectsUnclassified(t *testing.T) {
	rt := mustRuntime(t)
	seedBase(t, rt, false, "")
	rt.Seed("purchaseOrder", map[string]any{"id": "2001", "poNo": "PO-U", "storeId": "101", "warehouseId": "201", "supplierId": "501", "bizDate": "2026-12-24"})
	rt.Seed("receiptBatch", map[string]any{"id": "2201", "batchNo": "RB-U", "purchaseOrderId": "2001", "storeId": "101", "warehouseId": "201", "actualArrivedQty": int64(10), "bizDate": "2026-12-24", "status": "open"})
	rt.Seed("receiptAllocation", map[string]any{"id": "2301", "receiptBatchId": "2201", "allocStatus": "unclassified", "qty": int64(10), "stockedApplied": false})

	_, err := rt.ExecuteAction(context.Background(), "", "/clearLedger/receiptBatch", "2201", "close-batch", nil, receiptallocate.Handle, "closed", "status")
	if err == nil || !strings.Contains(err.Error(), "ERR_INVALID_STATE") {
		t.Fatalf("expected ERR_INVALID_STATE closing unclassified batch, got %v", err)
	}
}

func Test18_PurchaseMixedPricePoolAndUnpricedLines(t *testing.T) {
	rt := mustRuntime(t)
	seedBase(t, rt, false, "")
	seedStock(rt, "701", "401", 5, 8000)
	rt.Seed("purchaseOrder", map[string]any{"id": "2001", "poNo": "PO-MIX", "storeId": "101", "warehouseId": "201", "supplierId": "501", "bizDate": "2026-12-24", "status": "draft"})
	rt.Seed("purchaseLine", map[string]any{"id": "2101", "purchaseOrderId": "2001", "lineMode": "mixed_price_pool", "orderedQty": int64(30), "unitPriceCents": int64(8000)})
	rt.Seed("purchaseLine", map[string]any{"id": "2102", "purchaseOrderId": "2001", "lineMode": "exact_sku", "skuId": "401", "orderedQty": int64(4), "unitPriceCents": nil})

	rcpt, err := rt.ExecuteAction(context.Background(), "op-mix", "/clearLedger/purchaseOrder", "2001", "confirm", nil, purchaseconfirm.Handle, "confirmed", "status")
	if err != nil {
		t.Fatalf("mixed PO confirm failed: %v", err)
	}
	if mustInt64(t, rcpt.Result, "confirmedAmountCents") != 240000 {
		t.Fatalf("expected confirmedAmountCents=240000, got %+v", rcpt.Result)
	}
	bal, _ := rt.Get("inventoryBalance", "701")
	if mustInt64(t, bal, "purchaseInTransit") != 4 {
		t.Fatalf("expected exact_sku purchaseInTransit=4, got %v", bal["purchaseInTransit"])
	}
	sup, _ := rt.Get("party", "501")
	if mustInt64(t, sup, "apBalanceCents") != 240000 {
		t.Fatalf("expected AP=240000 (excluding unpriced line), got %v", sup["apBalanceCents"])
	}
}

func Test19_SkuChangeBarcodeDirectAction(t *testing.T) {
	rt := mustRuntime(t)
	seedBase(t, rt, false, "")
	rt.Seed("skuItem", map[string]any{"id": "403", "skuCode": "SKU-403", "spuId": "301", "colorName": "黑", "sizeSystem": "alpha", "sizeRaw": "S", "barcode": "00999888", "status": "active"})
	rt.Seed("skuItem", map[string]any{"id": "404", "skuCode": "SKU-404", "spuId": "301", "colorName": "灰", "sizeSystem": "alpha", "sizeRaw": "XL", "status": "archived"})
	rt.Seed("skuItem", map[string]any{"id": "401", "skuCode": "SKU-401", "spuId": "301", "colorName": "米白", "sizeSystem": "alpha", "sizeRaw": "M", "barcode": "00111222", "status": "active"})

	// Leading-zero preservation on active SKU.
	rcpt, err := rt.ExecuteAction(context.Background(), "op-bc-1", "/clearLedger/skuItem", "401", "change-barcode", map[string]any{"barcode": "00123456"}, skuchangebarcode.Handle, "", "")
	if err != nil {
		t.Fatalf("change-barcode failed: %v", err)
	}
	if rcpt.Result["barcode"] != "00123456" || rcpt.Result["oldBarcode"] != "00111222" {
		t.Fatalf("unexpected barcode result: %+v", rcpt.Result)
	}
	sku, _ := rt.Get("skuItem", "401")
	if sku["barcode"] != "00123456" || sku["status"] != "active" {
		t.Fatalf("sku barcode not updated cleanly: %+v", sku)
	}

	// Duplicate active barcode rejected.
	_, err = rt.ExecuteAction(context.Background(), "", "/clearLedger/skuItem", "401", "change-barcode", map[string]any{"barcode": "00999888"}, skuchangebarcode.Handle, "", "")
	if err == nil || !strings.Contains(err.Error(), "ERR_INVALID_INPUT") {
		t.Fatalf("expected duplicate barcode error, got %v", err)
	}

	// Archived SKU rejected.
	_, err = rt.ExecuteAction(context.Background(), "", "/clearLedger/skuItem", "404", "change-barcode", map[string]any{"barcode": "00777666"}, skuchangebarcode.Handle, "", "")
	if err == nil || !strings.Contains(err.Error(), "ERR_INVALID_STATE") {
		t.Fatalf("expected ERR_INVALID_STATE on archived SKU, got %v", err)
	}
}

func Test20_MP02FilteredQueriesBeyond100RowsAndMP05StructuredError(t *testing.T) {
	rt := mustRuntime(t)
	seedBase(t, rt, false, "")
	// Seed 150 unrelated inventoryBalance rows & 150 unrelated salesLine rows before target rows.
	for i := 1; i <= 150; i++ {
		noiseSKU := fmt.Sprintf("9%03d", i)
		rt.Seed("inventoryBalance", map[string]any{
			"id": fmt.Sprintf("80%03d", i), "balanceKey": "201|" + noiseSKU + "|DEFAULT",
			"warehouseId": "201", "skuId": noiseSKU, "binCode": "DEFAULT",
			"onHandGood": int64(50), "reservedQty": int64(0), "availableQty": int64(50),
			"pendingShipQty": int64(0), "purchaseInTransit": int64(0), "transferInTransit": int64(0),
			"returnPendingInspect": int64(0), "defectiveQty": int64(0), "borrowedInQty": int64(0),
			"lentOutQty": int64(0), "negativeDebtQty": int64(0), "movingAvgCostCents": int64(5000),
			"costStatus": "confirmed", "status": "normal",
		})
		rt.Seed("salesLine", map[string]any{
			"id": fmt.Sprintf("90%03d", i), "salesOrderId": "3999", "skuId": noiseSKU,
			"qty": int64(1), "dealPriceCents": int64(10000),
		})
	}
	seedStock(rt, "99001", "401", 10, 8000)
	seedStock(rt, "99002", "402", 10, 8000)
	rt.Seed("salesOrder", map[string]any{"id": "3001", "soNo": "SO-MP02", "storeId": "101", "warehouseId": "201", "customerId": "502", "bizDate": "2026-12-24", "status": "draft"})
	rt.Seed("salesLine", map[string]any{"id": "99101", "salesOrderId": "3001", "skuId": "401", "qty": int64(2), "dealPriceCents": int64(20000)})
	rt.Seed("salesLine", map[string]any{"id": "99102", "salesOrderId": "3001", "skuId": "402", "qty": int64(3), "dealPriceCents": int64(15000)})

	rcpt, err := rt.ExecuteAction(context.Background(), "op-mp02-ok", "/clearLedger/salesOrder", "3001", "confirm", nil, salesreserverel.Handle, "confirmed", "status")
	if err != nil {
		t.Fatalf("MP-02 filtered confirm failed beyond 100 rows: %v", err)
	}
	if mustInt64(t, rcpt.Result, "lineCount") != 2 {
		t.Fatalf("expected 2 target lines processed, got %+v", rcpt.Result)
	}
	b1, _ := rt.Get("inventoryBalance", "99001")
	b2, _ := rt.Get("inventoryBalance", "99002")
	if mustInt64(t, b1, "reservedQty") != 2 || mustInt64(t, b2, "reservedQty") != 3 {
		t.Fatalf("target balances not updated cleanly: b1=%+v b2=%+v", b1, b2)
	}
	noiseBal, _ := rt.Get("inventoryBalance", "80001")
	if mustInt64(t, noiseBal, "version") != 1 || mustInt64(t, noiseBal, "reservedQty") != 0 {
		t.Fatalf("unrelated noise balance mutated: %+v", noiseBal)
	}

	// Verify structured BusinessError with details on negative stock block.
	rt.Seed("salesOrder", map[string]any{"id": "3002", "soNo": "SO-MP05-ERR", "storeId": "101", "warehouseId": "201", "customerId": "502", "bizDate": "2026-12-24", "status": "draft"})
	rt.Seed("salesLine", map[string]any{"id": "99103", "salesOrderId": "3002", "skuId": "401", "qty": int64(99), "dealPriceCents": int64(20000)})
	_, err = rt.ExecuteAction(context.Background(), "", "/clearLedger/salesOrder", "3002", "confirm", nil, salesreserverel.Handle, "confirmed", "status")
	var bErr *engine.BusinessError
	if !errors.As(err, &bErr) {
		t.Fatalf("expected *engine.BusinessError, got %T (%v)", err, err)
	}
	if bErr.BusinessCode != "ERR_NEGATIVE_STOCK_BLOCKED" || bErr.Details["skuId"] != "401" {
		t.Fatalf("unexpected structured business error: %+v", bErr)
	}
}
