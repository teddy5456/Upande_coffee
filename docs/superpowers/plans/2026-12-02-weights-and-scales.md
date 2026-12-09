# Upande Weights & Scales Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build an offline PC weighing app that syncs tickets to the ERP, a generic Weights & Scales section in upande_sensors, and coffee allocation of each ticket to its next stage.

**Architecture:** The PC app (Python, SQLite, pywebview) owns the whole weighing lifecycle and an outbox. upande_sensors stores an idempotent read-only mirror of tickets and exposes push/pull. upande_coffee adds a Coffee Weighbridge Allocation that fills existing coffee documents, which keep posting the stock themselves.

**Tech Stack:** Python 3.12, pyserial, sqlite3, pywebview (WebView2 on Windows), stdlib urllib, and PyInstaller for the PC app. Frappe v16 / ERPNext for upande_sensors and upande_coffee.

**Spec:** `apps/upande_coffee/docs/superpowers/specs/2026-12-02-weighbridge-design.md`

## Global Constraints
- App name **"Upande Weights & Scales"**. Repo `~/vscodeProjects/upande-weights-scales`. Data in `%LOCALAPPDATA%\UpandeWeightsScales\` (on Linux: `~/.local/share/UpandeWeightsScales/`).
- Commits are credited to ghost-mann (`git -c user.name=ghost-mann -c user.email=iamaob8@protonmail.com`) with **no Claude co-author line**, in all three repos. Nothing is pushed.
- upande_sensors goes on branch `austin`. upande_coffee goes on a new branch `weighbridge` from `nursery` HEAD.
- Test site **webstore.localhost**, served at http://webstore.localhost:8012.
- DS3 frame: 12 bytes `STX(0x02) sign(+/-) 6 digits dp(0-6) 2 trailer bytes ETX(0x03)`. Trailer not validated. Frame text = uppercase hex bytes joined by single spaces.
- Stability defaults: 1.5 s, 3 frames, 0 kg tolerance, 2 s stale. Duplicate warning 10 min. Coffee tolerance 5 kg. Dispatch tolerance 2 %.
- Direction rule: Incoming needs first > second; Outgoing needs first < second. Net = |first − second| > 0.
- Ticket number `{prefix}-{n:06d}`, given locally at completion. ERP doc name = ticket number.

## Sync contract (shared by Tasks 3 and 8)
Auth header `Authorization: token <key>:<secret>`. JSON bodies.

`POST /api/method/upande_sensors.api.weighbridge.push`
```json
{"weighbridge": "KWB", "app_version": "1.0.0", "outbox_pending": 3, "waiting_vehicles": 1,
 "items": [{"uid": "KWB:ticket:KWB-000001", "kind": "ticket", "data": {
   "ticket_no": "KWB-000001", "load_type": "Cherry → wet mill", "direction": "Incoming",
   "party_type": "", "party_name": "", "vehicle": "KDA 123X", "driver": "OTIENO", "operator": "Jane",
   "item": "", "bags": null, "batch": "", "remarks": "",
   "first_kg": 12340, "first_time": "2026-12-02T08:14:03", "first_frame": "02 2B …", "first_manual": 0,
   "second_kg": 4200, "second_time": "…", "second_frame": "…", "second_manual": 0,
   "net_kg": 8140, "created_at": "…", "simulated": 0}},
  {"uid": "KWB:void:KWB-000001", "kind": "void", "data": {"ticket_no": "KWB-000001", "reason": "…", "voided_by": "Jane", "voided_at": "…"}},
  {"uid": "KWB:event:42", "kind": "event", "data": {"ts": "…", "actor": "Jane", "action": "CAPTURE_FIRST", "ticket_no": null, "detail": "…", "frame": "…"}}]}
```
→ `{"message": {"results": [{"uid": "…", "status": "created|exists|error", "message": ""}], "server_time": "…"}}`. Items are applied in order, each in its own savepoint. A row is treated as sent if its status is `created` or `exists`.

`GET /api/method/upande_sensors.api.weighbridge.pull?weighbridge=KWB`
→ `{"message": {"weighbridge": {"name","prefix","capacity_kg","min_weight_kg","stable_seconds","stable_min_frames","stable_tolerance_kg","stale_seconds","duplicate_warn_minutes","company_header","company_details","allow_simulator"}, "load_types": [{"name","direction","party_type","ask_item","ask_bags","ask_batch","ask_remarks","color","items":[…]}], "parties": {"Customer":[…],"Supplier":[…]}, "operators": […], "vehicles": […], "server_time": "…"}}`

## Review Focus
1. **Network drops in the middle of a push.** The ERP has created item 1 but the reply is lost, so item 1 is re-sent. It must come back as `exists` and must not raise → Task 8 `test_push_is_idempotent`; Task 3 `test_resend_after_lost_reply`.
2. **A void arrives before its ticket,** or the ticket is unknown. Return `error` and leave the item in the outbox so it retries later, without blocking the items behind it → Task 8 `test_void_before_ticket_is_error_not_crash`.
3. **Two waiting drafts for the same vehicle in different case or spacing** (e.g. "kda 123x " vs "KDA123X"). Vehicle normalisation is upper-case with single spaces, so "KDA 123X" and "KDA123X" are different vehicles (V3 behaviour); "kda  123x" equals "KDA 123X" → Task 2 `test_one_waiting_per_vehicle_normalised`.
4. **A ticket voided after it was allocated.** The ticket shows Void, the allocation stays, and the dashboard flags it → Task 8 `test_void_after_allocation_flags`.
5. **A frame whose parsed kg doesn't match the sent kg** (tampering or a client bug). Return `error` "frame does not match weight" and don't create the ticket → Task 8 `test_frame_mismatch_rejected`.

---

### Task 1: PC app scaffold, DS3 parser and stability monitor
**Files:** Create `wscales/__init__.py` (`APP_NAME="Upande Weights & Scales"`, `VERSION="1.0.0"`), `wscales/ds3.py`, `tests/test_ds3.py`, `pyproject.toml` (pytest config), `requirements.txt` (`pyserial>=3.5`, `pywebview>=5`), `.gitignore`.

**Interfaces — Produces:**
- `Frame(value: Decimal, hex: str, dp: int)`
- `make_frame(value, dp=0) -> bytes`
- `Parser().feed(data: bytes) -> list[Frame]`
- `parse_hex(hex: str) -> Decimal` (raises ValueError)
- `Monitor(cfg: dict)` with `.add(frame, t=None)` and `.snapshot(now=None) -> Snapshot(state, value, hex, age)`, where state ∈ {"NO_DATA","STALE","UNSTABLE","STABLE"}.

- [ ] Tests:
  - `make_frame(12340)` → `b"\x02+0123400" + b"00\x03"` (sign, 6 digits `012340`, dp `0`, trailer `00`);
  - round-trip via Parser for 0, 12340, −50, 123.45 with dp=2;
  - garbage before and after frames is skipped;
  - wrong ETX is skipped;
  - a frame split across two `feed` calls;
  - `parse_hex` of a made frame's hex;
  - Monitor: STABLE after 3 equal frames within 1.5 s; UNSTABLE when the spread is > tolerance; STALE when the last frame is older than 2 s; NO_DATA when empty.
- [ ] Run `pytest -q` → fail. Implement. Run → pass. Commit `feat: DS3 frame parser and stability monitor`.

### Task 2: Local store and weighing rules
**Files:** Create `wscales/store.py`, `tests/test_store.py`.

**Interfaces — Consumes:** Task 1 `make_frame`.

**Produces:** `Store(path)` with:
- `save_waiting(rec) -> int`, `waiting() -> list[dict]`, `waiting_for(vehicle) -> dict|None`, `cancel_waiting(id, reason, actor)`
- `complete(rec, waiting_id=None, confirm_duplicate=False) -> dict` (the ticket); raises `DuplicateWarning(ticket_no)` if confirm is needed
- `void(ticket_no, reason, actor)`, `mark_reprint(ticket_no, actor) -> int`, `tickets(text="", date_from=None, date_to=None) -> list`, `get(ticket_no)`
- `audit(action, actor, ticket_no=None, detail="", frame=None)`
- `outbox_batch(limit=50) -> list[dict]` (`uid`, `kind`, `data`), `outbox_mark_sent(uids)`, `outbox_count()`
- `cache_set(key, value)` / `cache_get(key, default)`
- `backup(folder, keep=30)`, `backup_if_needed(folder)`, `today_summary()`
- `norm_vehicle(s)`

Settings come from `cache_get("config")`: prefix, duplicate minutes.

- [ ] Tests:
  - one waiting record per vehicle (`test_one_waiting_per_vehicle_normalised`: " kda  123x" conflicts with "KDA 123X");
  - the first weight on a waiting record can't be updated (SQLite trigger);
  - `complete` with Incoming 1000→1200 raises ValueError, while Incoming 1200→1000 gives net 200;
  - numbering KWB-000001 then KWB-000002, with no gap after `cancel_waiting`;
  - `complete` writes the ticket and an outbox row `KWB:ticket:KWB-000001` in one transaction (inject an outbox insert failure → the ticket is absent);
  - `void` adds outbox `KWB:void:…`, and a second void raises;
  - deleting from the tickets or audit tables raises;
  - the duplicate within 10 min raises DuplicateWarning unless confirmed;
  - `outbox_mark_sent` removes the rows from the batch;
  - every `audit` call writes an outbox `event` row.
- [ ] Fail, then implement (WAL, `synchronous=FULL`, triggers as in V3), then pass. Commit `feat: local SQLite store with waiting vehicles, tickets, audit and outbox`.

### Task 3: Sync client
**Files:** Create `wscales/sync.py`, `tests/test_sync.py`.

**Interfaces — Consumes:** the Task 2 Store. **Produces:**
- `Client(base_url, key, secret, weighbridge, timeout=15)` with `.push(items, meta) -> dict` and `.pull() -> dict` (urllib; raises `SyncError`)
- `Syncer(store, client_factory)` with `.run_once() -> dict(sent:int, error:str|None)` and `.start(interval=30, pull_every=900)` (daemon thread with backoff up to 300 s). Status goes to `store.cache_set("sync_status", {...})`.

- [ ] Tests use `http.server` on a random port:
  - push sends the batch and marks sent only the `created`/`exists` results;
  - an `error` item stays in the outbox;
  - `test_resend_after_lost_reply`: the server records the items and then drops the connection, and the next run gets `exists` → sent;
  - pull stores `config`, `load_types`, `parties`, `operators`, `vehicles` in the cache;
  - with the server down, `run_once` returns an error and the outbox is unchanged.
- [ ] Fail, implement, pass. Commit `feat: outbox sync client`.

### Task 4: Serial reader, simulator, app API
**Files:** Create `wscales/scale.py` (`SerialSource(port, baud)`, `SimSource()` with `.set_target(kg)`, `ScaleReader(source_factory, monitor)` thread with auto-reconnect), `wscales/config.py` (local settings JSON in the data dir: erp_url, weighbridge, port, baud, api_key, and api_secret stored DPAPI-encrypted on Windows, base64 elsewhere, `pin_salt`/`pin_hash`), `wscales/api.py` (`AppApi`: the methods the UI calls, returning JSON-able dicts), `tests/test_api.py`.

**Produces (AppApi):**
- `state()` → live snapshot plus sync status, outbox count and today's summary
- `capture(which)` → refused unless STABLE and within min/capacity; uses the snapshot's frame
- `manual_weight(which, kg, reason, pin)`, `save_waiting(form)`, `load_waiting(id)`, `cancel_waiting(id, reason, pin)`
- `complete(form, confirm_duplicate=False)` → ticket plus HTML; `void(ticket_no, reason, pin)`, `reprint(ticket_no)` → HTML
- `tickets(query)`, `reference()` (cached pull data), `settings_get()` / `settings_save(data, pin)`, `set_pin(old, new)`, `sync_now()`, `vehicle_hints(vehicle)`, `sim_set(kg)`

- [ ] Tests (with SimSource):
  - capture is refused while UNSTABLE;
  - capture then complete makes a ticket whose `first_frame` parses back to `first_kg`;
  - a manual weight with a wrong PIN is refused; with the right PIN it sets `first_manual=1`;
  - a weight below `min_weight_kg` is refused.
- [ ] Fail, implement, pass. Commit `feat: scale reader, simulator and app API`.

### Task 5: UI, ticket print, entry point, packaging
**Files:** Create `wscales/ui/index.html`, `wscales/ui/app.css` (Upande theme: navy `#0B2545`, accent `#13A89E`, amber `#F4A300`, Inter/system font, big LED-style live weight), `wscales/ui/app.js`, `wscales/ticket.py` (`ticket_html(t, cfg, copy_no=0) -> str`, A5 portrait, VOID / DUPLICATE COPY / MANUAL WEIGHT banners), `wscales/__main__.py` (`--simulate`, `--browser [port]` dev mode serving the UI plus a JSON bridge `POST /api/<method>` on 127.0.0.1, `--data-dir`), `build_exe.bat`, `README.md` (install, first-run setup, fallback, building the exe).

The UI calls `window.pywebview.api.<m>` when present, otherwise `fetch('/api/<m>')`. Screens: Weigh (the layout in spec §4.3), Tickets, Settings (PIN-protected; ERP URL, weighbridge, key/secret, port, baud), and a first-run setup when the ERP URL is empty.
- [ ] Test `tests/test_ticket.py`: the HTML contains the ticket number, `NET`, "VOID —" when voided, "DUPLICATE COPY #2" for copy_no=2, "MANUAL WEIGHT" when manual.
- [ ] Smoke: run `python -m wscales --simulate --browser 8765 --data-dir /tmp/…`, then `curl -X POST localhost:8765/api/state` → JSON with `state`. Commit `feat: Upande-themed UI, A5 ticket and launcher`.

### Task 6: upande_sensors doctypes, roles, desk
**Files:**
- Create doctypes under `upande_sensors/upande_sensors/doctype/`:
  - `weighbridge` (+ child `weighbridge_operator`: `operator_name` Data, `active` Check);
  - `weighbridge_load_type`;
  - `weighbridge_load_type_item` (child: `item` Link Item);
  - `weighbridge_ticket`;
  - `weighbridge_event`.
- Modify `upande_sensors/install.py` (add step `seed_weighbridge_roles`: roles Weighbridge Device, Weighbridge Supervisor, Weighbridge Attendant, all `desk_access=1`), `upande_sensors/workspace_sidebar/sensors.json` (a "Weights & Scales" section: Weighbridge, Weighbridge Load Type, Weighbridge Ticket, Weighbridge Event, Weighbridge Summary).

Fields as in spec §5.1, with Weighbridge's name = `ticket_prefix` (autoname `field:ticket_prefix`). Also:
- Weighbridge gets `allocate_from` (Date) and `allow_simulator` (Check).
- Load Type autoname `field:load_type`; `allocation_handler` is Data, with options set by the client from `get_allocation_handlers`.
- Ticket autoname `field:ticket_no`, plus `simulated` (Check), `allocation_flag` (Data, e.g. "Voided after allocation").
- Ticket and Event perms: System Manager / Weighbridge Supervisor / Weighbridge Attendant read only. No create, write or delete for anyone (the API uses ignore_permissions).
- Weighbridge and Load Type: Supervisor full minus delete; Attendant read.

- [ ] `bench --site webstore.localhost migrate` succeeds; `frappe.get_meta("Weighbridge Ticket")` has `net_kg`. Commit `feat: Weights & Scales doctypes, roles and sidebar`.

### Task 7: Server parser, push/pull API, allocation registry
**Files:** Create `upande_sensors/api/weighbridge.py`, `upande_sensors/api/test_weighbridge.py`.

**Produces:**
- `push(weighbridge, items, app_version=None, outbox_pending=0, waiting_vehicles=0)` and `pull(weighbridge)`, both whitelisted. The caller must be the Weighbridge `device_user` or a System Manager.
- `parse_frame_hex(hex) -> float`
- `get_allocation_handlers() -> list[str]` (whitelisted; reads `frappe.get_hooks("weighbridge_allocation_handlers")`, a dict label→path)
- `set_allocated(ticket, allocation, kg)`, `release_allocation(ticket)`

Ticket insert rules:
- resolve the party by exact name for the load type's party_type;
- `allocation_status` = "To Allocate" if the load type has a handler and the ticket date ≥ `allocate_from` (blank = always) and not simulated-on-a-site-without-allow_simulator (that case is refused as an error); else "Not Required";
- gross/tare derived.

Void sets status Void plus `allocation_flag` if allocated. Push updates the Weighbridge `last_seen`, `app_version`, `outbox_pending`, `waiting_vehicles` via `db_set`.
- [ ] Tests:
  - `test_push_is_idempotent`;
  - `test_frame_mismatch_rejected`;
  - manual weight skips the frame check;
  - `test_void_before_ticket_is_error_not_crash`;
  - `test_void_after_allocation_flags`;
  - the event push is idempotent by uid (stored in `event_uid`, unique);
  - a non-device user gets PermissionError;
  - pull returns active load types and operators only;
  - an unmatched party is kept as `party_name` with party blank.
- [ ] Run `bench --site webstore.localhost run-tests --module upande_sensors.api.test_weighbridge` → pass. Commit `feat: weighbridge sync API with frame check and allocation registry`.

### Task 8: Summary report, A5 print format, V3 import, SPA tab
**Files:**
- Create `upande_sensors/upande_sensors/report/weighbridge_summary/` (Script Report; filters from/to date, weighbridge, view = Summary/Party/Day/Detail; Valid only).
- Create Print Format `upande_sensors/upande_sensors/print_format/weighbridge_ticket_a5/` (Jinja, `@page {size: A5 portrait; margin: 8mm}`).
- Create `upande_sensors/api/weighbridge_import.py`: `import_v3(weighbridge, file_url, mapping_json)`, Supervisor only. It reads the SQLite file or a CSV, creates tickets with `source`="V3 Import", `allocation_status`="Not Required", and `legacy_ticket_no`, and skips known numbers. Returns `{imported, skipped}`. Plus a test.
- Weighbridge form JS: an "Import V3 history" button (dialog: Attach, mapping grid V3 coffee_type+direction → Load Type).
- SPA: `frontend/src/pages/Scales.vue` + route `/scales` + Sidebar link; API `upande_sensors.api.weighbridge.dashboard()` returns per-bridge sync health, today's totals and the latest 50 tickets. Rebuild the frontend and commit the built assets as the repo does.
- [ ] Tests: import is idempotent (run twice → second run imported 0); the report's Detail view excludes Void. Commit `feat: weighbridge report, A5 print, V3 import and Scales tab`.

### Task 9: Coffee Weighbridge Allocation and handlers
**Files (upande_coffee, branch `weighbridge`):**
- Create doctypes `coffee_weighbridge_allocation` (submittable, autoname `CWA-.YYYY.-.#####`) and `coffee_weighbridge_allocation_row`.
- Create `upande_coffee/weighbridge/__init__.py`, `handlers.py`, `setup.py` (seed load types if missing), `test_weighbridge_allocation.py`.
- Modify `hooks.py`: `weighbridge_allocation_handlers` = {"Coffee Cherry Intake", "Coffee Drying Removal", "Coffee Internal Intake", "Coffee Outgrower Intake", "Coffee Dispatch"} → `upande_coffee.weighbridge.handlers.<fn>`; add `after_migrate` setup.
- Modify the Coffee Settings JSON (`weighbridge_tolerance_kg` 5, `dispatch_tolerance_pct` 2) and the Harvest Pickup JSON (`weighbridge_ticket` Link, read-only).
- Modify `custom_fields.py`: Delivery Note `weighbridge_ticket` (allow_on_submit), and Drying Assignment / Coffee Intake `weighbridge_ticket`.
- Modify `fixtures/workflow.json`: add transitions "Weigh by Ticket" (Draft→Weighed and Pending Weigh Approval→Weighed; roles Coffee Harvest Manager and Coffee Receiver; condition `doc.weighbridge_ticket`) and "Unweigh" (Weighed→Draft; Coffee Harvest Manager; condition `doc.weighbridge_ticket`).
- Modify `api/pickupapi.py:182`: if `doc.weighbridge_ticket`, weight = `total_weight_kg` (no scaling).

**Handler interface:** each handler is a module-level dict `{"label", "validate(alloc)", "on_submit(alloc)", "on_cancel(alloc)"}`. The allocation `handler` field is fetched from the ticket's load type.
- **Cherry:** rows target Harvest Pickup + `row_ref` (Harvest Pickup Detail name). The pickup is in Draft or Pending Weigh Approval, same date as the ticket, not already linked. Submit writes `weight_kg`, sets the link, and calls `apply_workflow(doc, "Weigh by Ticket")`. Cancel requires state Weighed, clears the weights, and calls `apply_workflow("Unweigh")`. Helper `propose_cherry_split(ticket, pickups) -> rows` (whitelisted), split by bucket share, whole kg, last row takes the remainder.
- **Drying Removal:** the target is a Drying Assignment with docstatus 0. Submit appends `type_removals` rows (coffee_type, final_weight_kg, target_bin). Cancel removes the rows it added (matched by a `weighbridge_ticket` stamp on the DA).
- **Internal / Outgrower Intake:** the allocation has a `sales_order` field. Submit inserts a draft Coffee Intake (is_internal 1 or 0; customer = ticket party for outgrowers) with items (`parchment_type` = Item, `qty_kg`, `source_warehouse`). Cancel deletes that intake if it's still a draft, otherwise refuses.
- **Dispatch:** the target is a Delivery Note for the ticket's customer. Validate computes DN kg = Σ items.qty, difference vs net, and requires `difference_reason` above `dispatch_tolerance_pct`. Submit sets `weighbridge_ticket` on the DN via db_set. Cancel clears it.
- Common: tolerance |Σ rows − net| ≤ 5 kg except Dispatch; one non-cancelled allocation per ticket; submit calls `set_allocated`, cancel calls `release_allocation`; the ticket must be Valid.
- [ ] Tests (create a ticket via `push` with a test weighbridge):
  - cherry split proposal 100 + 300 buckets on net 1000 → 250 / 750;
  - cherry submit → pickup Weighed with weights, ticket Allocated;
  - `receive_pickup` with a ticket moves the net with no scaling even when fewer buckets are counted;
  - cherry cancel → pickup Draft;
  - a tolerance breach is refused;
  - internal intake creates a draft Coffee Intake with the right qty;
  - dispatch over 2 % without a reason is refused;
  - a second allocation for the same ticket is refused.
- [ ] Migrate, run the tests → pass. Commit `feat: coffee weighbridge allocation with stage handlers`.

### Task 10: Coffee Weighbridge workspace, sidebar, dashboard
**Files:**
- Create workspace `upande_coffee/upande_coffee/workspace/coffee_weighbridge/coffee_weighbridge.json` and `upande_coffee/workspace_sidebar/coffee_weighbridge.json` (nursery pattern).
- Create `upande_coffee/www/coffee-weighbridge.html` + `.py` (login required; roles Coffee Harvest Manager / Coffee Receiver / Weighbridge Supervisor / System Manager).
- Create `upande_coffee/weighbridge/dashboard.py` → `get_dashboard(from_date=None, to_date=None)`, which returns sync health, the to-allocate queue, kg by load type (today and this week), stage flow, differences and flags, and cherry ticket vs buckets.
- Use the Upande theme from `/coffee-nursery`. Each queue row has an "Allocate" button → `/app/coffee-weighbridge-allocation/new?ticket=…`; the allocation form JS fetches the ticket and calls `propose_cherry_split`.
- [ ] `curl` the page as a Coffee Receiver test user → 200 with the queue. Commit `feat: Coffee Weighbridge workspace, sidebar and dashboard`.

### Task 11: End-to-end on webstore.localhost
- [ ] Create a Weighbridge `KWB` with device user `weighbridge-kaitet@upande.local` (role Weighbridge Device, API key) and `allow_simulator`=1.
- [ ] Run the PC app `--simulate --browser`, configured against :8012. Through the app API: cherry in, waiting, second weight, complete; sync → the ERP ticket is To Allocate.
- [ ] Stop the ERP server mid-run, complete 2 tickets, restart → both sync, with no duplicates.
- [ ] As the Coffee Receiver user: allocate to a fresh Harvest Pickup, receive it → the Stock Entry qty equals the ticket net.
- [ ] Write `docs/weighbridge.md` (coffee) with the go-live steps: create the device user and key, the Weighbridge, set `allocate_from`, install the exe, keep V3 until the trial ends, import V3 history.
