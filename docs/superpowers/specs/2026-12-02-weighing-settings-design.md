# Weighing settings in Upande Sensors Settings — design

Date: 2026-12-02. Approved by the user in conversation. It follows `2026-12-02-weighbridge-design.md` and replaces its configuration part.

## Why
Configuration had ended up in two places: the Weighbridge and Load Type doctypes in the ERP, and the PC app's own Settings screens. Those screens held lists, print layout, produce profiles, field labels and load types. The user wants **one global settings page in upande_sensors** that manages everything. It must cover several scales and several crops, and be as dynamic as possible. The PC exe only weighs, prints, queues and syncs.

## Decisions (user)
- **One global settings page:** a **Weights & Scales** tab on the single **Upande Sensors Settings**. It replaces the Weighbridge, Weighbridge Load Type and Weighbridge Operator doctypes.
- **Several scales and several crops**, configured in tables.
- **Scales are tied to crops.** A scale lists the crops it weighs, and its operator only sees those crops' load types and fields.
- **The PC is read-only for anything the ERP manages** once it is connected. Local editing stays only for a PC with no ERP set up.

## Layout (Upande Sensors Settings → Weights & Scales)
| Table / section | Child doctype | Columns |
|---|---|---|
| Scales | Weighing Scale | ticket_prefix (unique, the scale's id), title, active, crops (comma list of crop names), device_user, company, sensor_site, allocate_from, allow_simulator, com_port, baud_rate, indicator_model, capacity_kg, min_weight_kg, stable_seconds, stable_min_frames, stable_tolerance_kg, stale_seconds, duplicate_warn_minutes, company_header, company_details; read-only sync status: last_seen, app_version, outbox_pending, waiting_vehicles |
| Crops | Weighing Crop | crop (unique), active, ticket_title, units (one per line) |
| Load types | Weighing Load Type | crop, load_type (unique), direction, active, color, allocation_handler, party_type, ask_item, ask_bags, ask_batch, ask_remarks, items (item codes, one per line) |
| Fields | Weighing Field | crop, field (driver/party/item/unit/bags/batch/remarks/extra), label, show (auto/always/hidden), required, field_type (text/number/list — extra only). Up to 5 extra rows per crop |
| Lists | Weighing List Value | list (operator/vehicle/driver/batch/party/remarks/unit or an extra list field's label), value, crop (blank = all) |
| List rules | Weighing List Rule | list, only_listed |
| Print | plain fields | print_logo (Attach Image), print_logo_height_mm, print_logo_align, print_title, print_company_name, print_company_details, print_footer, print_signatures (lines), print_paper (A5/A4), checks for each printed field |

Frappe limits behind this layout:
- A table can't hold another table, so fields, load types and lists are flat tables with a Crop column.
- A table row can't be a link target, so Weighbridge Ticket and Weighbridge Event store `weighbridge` (the scale prefix) and `load_type` as Data.

Tickets gain `crop`, `unit` and `extra` (JSON of label → value).

**Permissions:** weather fields move to permlevel 1 (System Manager and IoT Manager). The weighing tab is permlevel 0, which **Weighbridge Supervisor** can write.

**Buttons** on the settings form: *Add crop from template* (Coffee, Avocado, Flowers, General, the same as the PC profiles), *Import V3 history* (pick a scale), and *Tickets*.

## Sync contract changes
`pull(weighbridge=<prefix>)` returns everything it returns today, plus:
- `managed: true`
- `weighbridge.crops`, `weighbridge.com_port` and `weighbridge.baud_rate`
- `crops`: [{name, ticket_title, units:[…]}], only this scale's active crops
- `load_types`: only the scale's crops. Each has a `crop` key and `items` as a list of codes.
- `field_configs`: {crop: {"profile": crop, "fields": {key: {label, show, required}}, "custom": [{key: "c1".., label, type, show, required}]}}
- `lists`: {kind: [values]}. Kinds are operator, vehicle, driver, batch, party, remarks and unit, plus `x:<extra label>` for extra list fields. Rows with a crop are included only when that crop belongs to the scale.
- `list_strict`: {kind: bool}
- `print_layout`: the PC's layout dict. The logo is sent as a data: URI (≤ 2 MB), or "" for none.
- `operators` = lists.operator. `vehicles` = the vehicle list plus ticket history, as today.

`push` ticket data may carry `crop`, `unit` and `extra`, and all three are stored. If `crop` is missing, it is taken from the load type.

Live sync status is written onto the scale row.

## Coffee (upande_coffee)
- Seeds the **Coffee** crop, the six coffee load types and the Coffee field labels into the settings. Seed colours that were never edited are recoloured.
- The allocation, dashboard and allocation form read load types through sensors helpers (`get_load_type`, `get_load_types`) instead of the doctype.
- The workspace and sidebar link to the settings page.

## Migration
A post-model-sync patch:
- copies Weighbridge rows into scales (crops = Coffee when there are coffee load types, otherwise General);
- copies load types into rows (crop Coffee when the handler starts with "Coffee", otherwise General);
- copies operators into the operator list;
- then deletes the three old doctypes and their child tables.

Nothing is deployed to live yet, so this only matters for the bench.

## Left to the builder
Form layout details, wording and the test fixtures.
