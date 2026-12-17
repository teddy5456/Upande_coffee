# Weighbridge type, grade and outturn lot Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Coffee type from bin stock, operator-picked dry-mill outturn lot, ERP-written lot on tickets, grade check on dispatch.

**Architecture:** ERP-only (upande_coffee). Bin type resolver in `post_harvest/bins.py`; lot list sync + lot lookup in new `weighbridge/lots.py`; auto builders and handlers call them; allocation stores `outturn` and writes it to the ticket.

**Tech Stack:** Frappe v16, IntegrationTestCase, bench site webstore.localhost (tests run with the worktree first on PYTHONPATH).

**Spec:** `docs/superpowers/specs/2026-12-17-weighbridge-type-grade-lot-design.md`

## Global Constraints
- No PC app change; no change to upande_sensors.
- A Sales Order save must never fail because of the lot-list sync.
- Lot list = newest 10 open estate lots; List rule `batch` only_listed = 1.
- Ticket batch is written only when empty (or equal to what this allocation wrote); cancel clears only its own value.

## Review Focus
- Bin holding a fixed type in settings → still that type (old behaviour) — test in Task 1.
- Bin with zero stock → "To check" with a message naming the bin — Task 1.
- Lot typed that matches an outgrower's order, not the estate's → refused — Task 2.
- DN with no batches → outturn blank, no error — Task 3.
- Sensor Settings save raising during sync → Sales Order still submits, error logged — Task 2.

---

### Task 1: Bin type from stock
**Files:** Modify `upande_coffee/post_harvest/bins.py`, `upande_coffee/weighbridge/auto.py` (`_bin_item`); Test `upande_coffee/weighbridge/test_weighbridge_auto.py`
**Produces:** `bins.bin_item(warehouse) -> str` (parchment item code); `bins.contents(warehouse) -> list[dict(item, parchment_type, kg)]`.
- [ ] Tests: `test_bin_item_single_type_from_stock` (blank-type bin with only P2 stock → P2 item); `test_bin_item_fixed_type_wins`; `test_bin_item_mixed_throws` (message contains both type names); `test_bin_item_empty_throws`; `test_dry_mill_auto_mixed_bin_flags` (ticket flag starts "To check:").
- [ ] Run → fail. Implement; `_bin_item` delegates to `bins.bin_item`. Run → pass. Commit.

### Task 2: Dry-mill lot (operator list) 
**Files:** Create `upande_coffee/weighbridge/lots.py`; Modify `weighbridge/auto.py` (`_internal`), `hooks.py` (Sales Order on_submit/on_cancel/on_update_after_submit), `weighbridge/setup.py` (sync in after_migrate); Test `weighbridge/test_weighbridge_lots.py`
**Produces:** `lots.open_estate_lots(limit=10) -> list[str]`; `lots.estate_order_for(lot) -> str` (throws when unknown/closed/not estate); `lots.sync_lot_list(doc=None, method=None)`.
- [ ] Tests: `test_open_estate_lots_newest_first_excludes_closed_and_outgrower`; `test_sync_writes_batch_list_and_rule` (Sensor Settings list_values crop Coffee list batch == lots; list_rules batch only_listed 1; other lists untouched); `test_sync_failure_does_not_block_so`; `test_dry_mill_auto_uses_ticket_lot`; `test_dry_mill_auto_without_lot_flags`.
- [ ] Run → fail. Implement. Run → pass. Commit.

### Task 3: Lot onto ticket + grade check + office form
**Files:** Modify `doctype/coffee_weighbridge_allocation/{.json,.py,.js}`, `weighbridge/handlers.py` (Dispatch.validate), `weighbridge/lots.py` (`outturn_for(alloc) -> str`); Test `weighbridge/test_weighbridge_lots.py`
- [ ] Tests: `test_intake_submit_writes_outturn_to_ticket_and_cancel_clears`; `test_dispatch_outturn_from_dn_batches`; `test_dispatch_grade_not_on_dn_warns`.
- [ ] Add `outturn` Data read-only field. Form: pre-fill Sales Order from ticket lot, bin + type from links (call `bins.contents` via whitelisted `upande_coffee.weighbridge.lots.bin_contents`); show type + bin columns for Bin → bin.
- [ ] Run whole weighbridge suite → pass. Commit; update docs/weighbridge.md go-live section.
