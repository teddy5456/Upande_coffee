# Final Quality Analysis Report Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Digitise Endebess Coffee's paper cupping form as a submittable report per Normal outturn statement, opened from the Outturn Journey and a Quality side-menu page.

**Architecture:** Five new doctypes in module Upande Coffee (report + grade child, option list + option child, marks band). Seed data and pure lookup helpers in `upande_coffee/quality/`. A whitelisted API `api/cuppingapi.py` serves the dashboard popup / list / guide. Standard print format in the paper layout.

**Tech Stack:** Frappe/ERPNext v16, Jinja print format, vanilla JS inside `www/coffee-dashboard.html`.

**Spec:** `docs/superpowers/specs/2026-12-17-final-quality-analysis-report-design.md`

## Global Constraints

- Commits credited to ghost-mann only, no Claude co-author line. Built for the next deploy; nothing is changed on live.
- Lists and the guide come from DB rows, never hard-coded in the UI. Seed values live only in `quality/seed.py`.
- Never block an outturn, a dispatch or an invoice. The cup label mismatch is a warning only.
- Normal outturn statements only, and only submitted ones. The checker (submitter) must not be cupped_by.
- Roles: System Manager and Coffee Harvest Manager write/submit; Coffee Harvest User reads.

## Review Focus

1. A mark of 7.55 or 5.95 (in a printed gap) → the band below the next bound (C+ / D+), not None.
2. Class "6++" → D= (the first band in guide order), never an error.
3. Re-cup after a cancel with no amend → new name `QA-<ot>-1`, not a duplicate-name crash.
4. A cancelled outturn statement that has a submitted report → the cancel still works, and the amendment re-links the report.
5. A grade item named "Coffee Grade AA-OG" → marked on_statement for AA.

---

### Task 1: Seed data + lookup helpers
**Files:** Create `upande_coffee/quality/__init__.py`, `quality/seed.py` (OPTIONS ordered dict list→values, BANDS list of dicts, LABEL_MATCH class→labels, GRADES 15 codes, `seed_cupping_lists()` idempotent), `quality/cupping.py` (`pick_mark(bands, mark)->dict|None`, `pick_class(bands, cls)->dict|None`, `bands()`, `band_for_mark(mark)`, `band_for_class(cls)`, `classes()->list[str]`, `label_agrees(cls,label)->bool`, `meaning(cls)->str` "FAQ · MBLMA (...)"). Patch `patches/seed_cupping_lists.py`; `setup.after_install` calls the seeder.
Tests `tests/test_cupping.py::TestBands`: marks 0→E=, 1.0→E=, 1.1→E-, 7.5→C+, 7.55→C+, 7.6→B/C, 8.5→B, every lower bound, -0.1/8.6/None/"x"→None; every class; 6++→D=; "9"→None.

### Task 2: Doctypes + validation
**Files:** doctypes `cupping_option` (option_list Select, value, sort_order, disabled; autoname `format:{option_list}-{value}`, title value), `cupping_option_item` (istable, option Link), `cupping_marks_band` (autoname field:score), `coffee_quality_analysis_grade` (grade, cbk_class, meaning, on_statement), `coffee_quality_analysis` (submittable, fields per spec; autoname `QA-{outturn_no}` with next free `-n`). The controller validates required fields, a Normal + submitted statement, one live report per statement, list membership of each option, class ∈ classes(); it prefills the 15 grades, fills meaning, defaults coffee_year from the season, checks submitter ≠ cupped_by, and gives the mismatch msgprint. Hooks: the Outturn Statement before_cancel ignores the report link; on_submit of an amended statement re-links live reports.
Tests `TestReport`: required fields, a bad class is refused, blank is allowed, a second live report is refused, a mismatch saves with a warning, a self-check submit is refused, the sample 12EM0006 sheet saves and submits by a second user, the print renders "—" and "FAQ".

### Task 3: API + print format
`api/cuppingapi.py`: `get_guide()`, `lookup_mark(mark)`, `list_reports(**filters)`, `get_report(name=None, outturn_statement=None)`, `save_report(data)`, `submit_report(name)`, `recup(name)` (cancel + amend draft). `journeyapi.get_journey` outturns carry `qa: {name, docstatus}|None`. Print format `final_quality_analysis_report` (standard, paper layout, logo, all options with ticks), the doctype's default print format.
Tests: save/get round trip, list filters, journey qa field.

### Task 4: Dashboard UI
Journey Milling: a chip and a Quality report / Open button per submitted Normal outturn. Popup `.qam` (Edit / Preview, Save, Checked: submit, Print, Re-cup). Side menu "Quality" (view `quality`): Reports tab with filters + table, Guide tab + mark box. Desk JS: set_query per link, class hint.
Verify: screenshot on the bench preview at desktop and 390px; no console errors.
