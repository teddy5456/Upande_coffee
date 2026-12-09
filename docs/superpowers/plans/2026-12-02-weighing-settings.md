# Weighing settings Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans. Steps use checkbox (`- [ ]`) syntax.

**Goal:** Move all weighing configuration into the Weights & Scales tab of Upande Sensors Settings (several scales tied to crops), and make the PC app read it.

**Architecture:**
- Child-table doctypes on the single Upande Sensors Settings replace the Weighbridge, Weighbridge Load Type and Weighbridge Operator doctypes.
- The `pull` call gains crops, field configs, lists and print layout.
- The PC app caches these and becomes read-only when an ERP is set up.

**Tech Stack:** Frappe v16 (Python, JSON doctypes, form JS); PC app Python + vanilla JS.

**Spec:** `docs/superpowers/specs/2026-12-02-weighing-settings-design.md`

## Global Constraints
- Commits are credited to ghost-mann (`git -c user.name=ghost-mann -c user.email=iamaob8@protonmail.com`), with no Claude co-author line.
- upande_sensors branch `austin`; upande_coffee branch `weighbridge`. PC app repo master.
- Do not push to Teddy's origin. Nothing is deployed to live.
- Test site webstore.localhost.

## Review Focus
- **A scale whose crops are blank or misspelt.** Pull refuses it with a clear message, and validation catches the misspelling on save.
- **Two load types with the same name in different crops.** Rejected, because tickets store only the name.
- **A ticket pushed with a load type from a crop the scale doesn't weigh.** Accepted, since it was weighed, and flagged like an unknown load type.
- **Migration run twice.** Idempotent.
- **A PC with an old cache from before this change.** Pull overwrites it, and local edits are refused while an ERP is set up.

### Task 1: Settings doctypes, permissions, migration patch (sensors)
- Create the child doctypes Weighing Scale, Crop, Load Type, Field, List Value and List Rule.
- Add the Weights & Scales tab and the print fields to the Upande Sensors Settings JSON, and move the weather fields to permlevel 1.
- Validate in `upande_sensors_settings.py`:
  - unique prefixes, crops and load types;
  - a scale's crops must exist;
  - handlers must be known;
  - at most 5 extra fields per crop;
  - only extra fields have a field_type;
  - list names must be known kinds or extra list labels.
- Ticket and Event: `weighbridge` and `load_type` become Data. Add `crop`, `unit` and `extra` to the ticket.
- Patch `weighbridge_to_settings` (post_model_sync).
- Delete the old doctype folders.
- Tests: validation cases, plus the patch copying a legacy bridge.

### Task 2: API (sensors)
- Helpers: `get_scale(prefix)`, `get_load_type(name)` and `get_load_types(crop=None, active_only=True)`. The helpers are whitelisted with a ticket-read check.
- `_device_bridge` reads the scale row.
- `push` stores crop, unit and extra, and writes the status onto the row.
- `pull` adds the new keys (spec).
- `dashboard` reads the scales from settings.
- Update the import, the report filters, the print format (scale header from the row), the sidebar link, Scales.vue's empty-state text and the settings form JS buttons.
- Port tests: `test_weighbridge.py` and `test_weighbridge_import.py` use settings rows. New tests: pull shape (crop filter, field_configs, lists, strict, print logo); push stores unit/extra/crop; off-crop load type flagged.

### Task 3: Coffee
- Rewrite `setup.ensure_load_types` against the settings (Coffee crop plus load type rows, with recolouring).
- The allocation py and js and the dashboard use the helpers.
- The workspace and sidebar link to Upande Sensors Settings.
- Update docs/weighbridge.md.
- Port the coffee tests.

### Task 4: PC app (delegated, parallel)
- Sync caches the new keys.
- Field config is chosen per load-type crop.
- Lists, strict rules, print layout and units come from the ERP when it is managed.
- The Settings screens for Lists, Print, Fields and Load types are read-only when an ERP is set up.
- Tickets send `crop`.
- Tests stay green, and new ones cover these.

### Task 5: e2e on webstore, final review, push
Migrate webstore, check the settings form, sync the PC app, weigh, then allocate in coffee. Run the final review and push the branches.
