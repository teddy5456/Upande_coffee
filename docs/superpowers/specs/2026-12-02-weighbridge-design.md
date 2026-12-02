# Upande Weights & Scales: offline PC app + ERP "Weights & Scales" + Coffee Weighbridge

Date: 2026-12-02 · Test site: webstore.localhost (upande_sensors and upande_coffee installed)

## 1. Intent

Kaitet's coffee weighbridge PC runs a stand-alone Python/Tkinter program,
"Coffee Weighbridge System V3" (copy in `~/weighbridge/Coffee_Weighbridge_System_V3`).
It reads an XK3190-DS3 indicator on COM1 and keeps its own SQLite database. The ERP
knows nothing of it, so loads are typed in again by hand (Harvest Pickup "Weigh").

The user wants:
- a **fresh offline desktop app** on the weighbridge PC, in the Upande theme and better
  than V3. It weighs with no network and saves locally, then syncs to the ERP when the
  line is up;
- a generic **"Weights & Scales" section in upande_sensors**, since a weighbridge is a
  field device;
- a **coffee section in upande_coffee** (workspace, sidebar, dashboard, doctypes).
  After weighing, each load is **allocated to the next step** of the coffee process;
- **load types as a configurable list**.

**Every load movement is weighed** (user, 2026-12-02): cherry into the wet mill or
onto the tables, tables to storage, parchment to the dry mill, outgrower parchment
in, clean coffee out. So the weighbridge net is the **quantity of record** for each
stage move.

Why: one record of every weighed kg, no double typing, and stock that follows what
was weighed. Accurate coffee stock is the open problem behind the `stock-rework` work.

## 2. Goals / non-goals / anti-goals

**Goals**
- Weighing never stops for a network drop. Nothing weighed is ever lost.
- The V3 operator flow is kept: live weight, stable light, first and second weight,
  waiting vehicles, A5 ticket, void-not-delete, audit, reports.
- Every ticket reaches the ERP exactly once, with the raw scale frames.
- Weighed loads queue for allocation. Allocation fills the existing coffee documents
  with the ticket's kg, and those documents keep moving the stock.
- Load types, weighbridges and stability settings are configuration, managed in the ERP.

**Non-goals (this round)**
- Live weight on other devices.
- Phone apps.
- Auto-update of the PC app (a manual `.exe` copy over RustDesk is fine).
- Deploying or pushing anywhere.
- Validating the DS3 trailer/checksum. The algorithm is unknown, so frames are
  stored for later.

**Anti-goals**
- A typed weight passing as a scale weight.
- A ticket edited or deleted after saving.
- One ticket's kg moving stock twice.
- Allocations that don't match the ticket.
- Breaking the hand-typed coffee flow for days the bridge is down.

## 3. Approaches (decided)

| | Approach | Trade-off |
|---|---|---|
| A | ERP page in Chrome reads COM1 (Web Serial) | No install, but weighing stops when the network drops |
| B | PC helper streams live weight to the ERP | Live weight anywhere, but still needs the network to weigh |
| **C ✔** | **Offline PC app, syncs tickets to the ERP** | Weighing never stops; the app is installed and updated by copying an `.exe` |

The user picked **C**, as a **fresh app** (V3 used as a reference only, no code copied).
Reason: network drops at the weighbridge must not stop weighing or lose loads.

## 4. The PC app: "Upande Weights & Scales" (`upande-weights-scales`)

Repo `~/vscodeProjects/upande-weights-scales`. Local git, credited to ghost-mann, no
Claude line. Not pushed.

### 4.1 Stack (my calls)
- **Python 3.12**, `pyserial` for COM1, `sqlite3` (WAL, synchronous=FULL) for local
  storage, `pywebview` for the window. The UI is plain HTML/CSS/JS in the Upande theme,
  shown through **Edge WebView2**, which is already installed on that PC.
- One `.exe` built with PyInstaller (`--onefile --noconsole`). Data goes to
  `%LOCALAPPDATA%\UpandeWeightsScales\` (db, backups, tickets, logs), never next to the
  exe. That avoids V3's "running from Temp" problem.
- `--simulate` runs a fake DS3 against a separate TEST database (as V3 does) for
  training and bench testing.

### 4.2 Scale reading (ported behaviour, fresh code)
- DS3 frame: STX, sign, 6 digits, decimal position, 2 trailer bytes, ETX
  (12 bytes). Garbage between frames is skipped.
- States: NO DATA / STALE (no frame for `stale_seconds`) / UNSTABLE / STABLE (≥
  `stable_min_frames` within `stable_seconds`, spread ≤ `stable_tolerance_kg`).
  Capture is enabled only when STABLE.
- The reader runs on its own thread and reconnects automatically if the cable or
  port drops.

### 4.3 Operator screen
```
┌ UPANDE WEIGHTS & SCALES · Kaitet ───── ● Scale COM1 ─ ● ERP synced 10:42 (0 waiting) ┐
│  ┌──────── LIVE ────────┐   Load type [Cherry → wet mill ▾]                        │
│  │      12,340 kg       │   Vehicle   [KDA 123X]  ↳ last: driver Otieno, KL estate │
│  │      ● STABLE        │   (fields shown per load type: party, item/type, bags…)  │
│  └──────────────────────┘   First   12,340 kg 08:14   [Capture first]              │
│  Waiting vehicles           Second       — kg         [Capture second]             │
│  KDA 123X Cherry 12,340 2h  Net          — kg                                      │
│  KBZ 9Y   Parch.  8,100 1d⚠ [Save as waiting] [Save & print] [Clear]               │
│  Today: 14 tickets · in 38,420 kg · out 6,000 kg            [Tickets] [Reports]    │
└────────────────────────────────────────────────────────────────────────────────────┘
```
- **Waiting vehicles:** these are local pending records, one open per vehicle. Their
  first weight is locked. Amber after 24 h. Typing a waiting vehicle's number offers
  to load it.
- **Save & print:** gives the next **local ticket number** at completion,
  `{prefix}-{n:06d}`, with the prefix from the weighbridge config (e.g. `KWB-000001`).
  Cancelled waiting vehicles never use a number, so there are no gaps. Then it prints
  the A5 ticket through the WebView print dialog.
- **Rules kept from V3:**
  - direction order: Incoming = heavier first, Outgoing = lighter first;
  - duplicate warning (same vehicle and net within N min);
  - a re-capture needs a confirm and is audited;
  - void needs a reason (voids are synced too);
  - reprint is marked DUPLICATE COPY #n.
- **Manual weight** (scale broken): needs the supervisor PIN and a reason. The
  ticket and print show "MANUAL WEIGHT". Synced with `manual=1`.
- **Supervisor PIN:** a local PIN guards void, cancel-waiting, manual weight and
  settings. Operators pick their name from the operator list synced from the ERP.
- **Local append-only audit table.** Triggers block delete and update, as V3 does.
  Audit rows sync too.
- **Backups:** a daily backup plus one on exit, keeping the last 30.
- **Reports:** a local quick summary (today, by load type, by party), as CSV or
  printable. Full reporting lives in the ERP.

### 4.4 Sync (outbox)
- Each completed ticket, void and audit row is written in the **same SQLite
  transaction** as an outbox row. A sync thread posts outbox rows in order every 30 s
  while online, with backoff on failure, and marks a row sent only on HTTP 200.
- **Idempotent:** the ERP keys tickets by `(weighbridge, ticket_no)`. Re-sending
  returns 200 "already have it".
- **Pull** (every 15 min and on start): load types (with field rules), parties
  (Customers/Suppliers named on load types), vehicles, operators, and the weighbridge
  config (prefix, stability, capacity, company header). Cached locally, so the form
  works offline. A load type added in the ERP appears on the PC at the next pull.
- **Heartbeat:** every sync call updates `Weighbridge.last_seen` and
  `outbox_pending` in the ERP.
- **Auth:** an API key/secret for a dedicated ERP user (e.g.
  `weighbridge-kaitet@…`) with role **Weighbridge Device**, entered once in settings.
  Stored with Windows DPAPI (`win32crypt`) so it isn't plain text.
- Waiting (pending) vehicles are **not** synced. They exist only on the PC until
  completed. The ERP shows the count through the heartbeat.

## 5. ERP, upande_sensors: "Weights & Scales"

Repo apps/upande_sensors, branch `austin`. Credit ghost-mann only, no Claude mention.

### 5.1 DocTypes
- **Weighbridge** (one per bridge):
  - title, `sensor_site`, `company`, `active`;
  - `indicator_model` (Select `XK3190-DS3`), `baud_rate` 9600;
  - stability fields (V3 defaults 1.5 s / 3 frames / 0 kg / 2 s stale);
  - `capacity_kg`, `min_weight_kg`, `ticket_prefix` (unique), `duplicate_warn_minutes`,
    `company_header`, `company_details`;
  - `device_user` (Link User), `operators` (child: operator name, active);
  - read-only `last_seen`, `outbox_pending`, `waiting_vehicles`, `app_version`.
- **Weighbridge Load Type** (the configurable list):
  - `load_type`, `direction`, `active`, `color`;
  - `party_type` (None / Supplier / Customer);
  - `ask_item` + `item_group` (limits the Item picker), `ask_bags`, `ask_batch`,
    `ask_remarks` (Check: which fields the PC form shows and requires);
  - `allocation_handler` (Select from the hook registry, §5.3; blank = no allocation).
- **Weighbridge Ticket.** A read-only mirror, created only by sync or import:
  - `weighbridge`, `ticket_no` (unique per weighbridge; doc name =
    `{prefix}-{n:06d}`), `load_type`, `direction`, `party_type`/`party`,
    `party_name` (text as typed);
  - `vehicle`, `driver`, `operator`, `item`, `bags`, `batch`, `remarks`;
  - first and second `kg`/`time`/`frame`/`manual`, `gross_kg`, `tare_kg`, `net_kg`;
  - `status` (Valid / Void), `void_reason`, `voided_by`, `voided_at`;
  - `source` (PC App / V3 Import), `legacy_ticket_no`;
  - `allocation_status` (Not Required / To Allocate / Allocated), `allocated_kg`,
    `allocation` (Link).

  Nobody has write or delete permission (system only). Not submittable: Valid/Void is
  enough, since the PC owns the lifecycle.
- **Weighbridge Event:** audit rows synced from the PC, plus ERP-side events
  (ALLOCATE, ALLOCATION_REVERSED, IMPORT). No write or delete for any role.

### 5.2 Sync API (`upande_sensors/api/weighbridge.py`, role Weighbridge Device)
- `push(weighbridge, items[])`: items are tickets, voids and events. For each one it
  checks that the weighbridge belongs to the calling user and re-parses each frame
  to confirm it matches the kg (manual weights are flagged, not parsed). Each item
  is inserted idempotently and the per-item result is returned. Voiding a ticket
  that is already allocated is still recorded, and its allocation gets a "ticket
  voided" flag on the coffee dashboard. The bridge is the truth; a human reverses
  the allocation.
- `pull(weighbridge)`: config, load types, parties, items, operators.
- `heartbeat` is folded into both calls.
- The party sent as text is resolved to a Customer/Supplier by exact name. If there's
  no match, `party` is left blank and `party_name` is kept; the allocation form asks
  for the party.

### 5.3 Allocation hook (keeps sensors generic)
- `hooks.py` key `weighbridge_allocation_handlers = {label: dotted.path}`, collected
  for the Load Type Select options.
- When a ticket arrives with a handler and it's after the weighbridge's
  `allocate_from` date, the status is To Allocate. Otherwise it's Not Required.
- `set_allocated(ticket, allocation)` / `release_allocation(ticket)` are called by
  allocation docs.

### 5.4 Desk & reports
- Add entries to the existing `sensors` workspace sidebar: Weighbridges, Load Types,
  Tickets, Events, Weighbridge Summary.
- Script Report **Weighbridge Summary** (by load type / party / day / detail, voids
  excluded).
- Weighbridge form shows sync health (last seen, outbox waiting, version). The sensors
  SPA gets a small "Weights & Scales" tab: today's tickets per bridge, sync health,
  and a ticket list.
- Print Format **Weighbridge Ticket A5** for reprints from the ERP (same layout as
  the PC print).
- Roles:
  - **Weighbridge Device**: the API user;
  - **Weighbridge Supervisor**: setup and import;
  - read access for Weighbridge Attendant and the coffee roles.

### 5.5 V3 history import
The supervisor uploads V3's `weighbridge.db` (read-only `sqlite3`) or its CSV.
- Tickets are created with `source`=V3 Import and `legacy_ticket_no`. Re-import skips
  numbers already loaded.
- **Imported history is always Not Required.** It was already typed into the coffee
  documents by hand, so queueing it would double-count.
- Parties are matched by exact name, otherwise kept as `party_name`. V3 coffee_type
  plus direction map to a load type through a mapping grid on the import dialog.

## 6. ERP, upande_coffee: Coffee Weighbridge

Repo apps/upande_coffee. New branch `weighbridge` from `nursery` HEAD. Local only,
ghost-mann, no Claude line.

### 6.1 Load types seeded by coffee (if missing; users can rename or add)
| Load type | Dir | Party | Handler → fills |
|---|---|---|---|
| Cherry → wet mill | In | – | **Cherry Intake** → Harvest Pickup |
| Cherry → drying tables | In | – | **Cherry Intake** → Harvest Pickup (+ Drying Assignment initial weight) |
| Tables → storage bins | In | – | **Drying Removal** → Drying Assignment |
| Bins → dry mill | In | – | **Internal Intake** → Coffee Intake (internal) |
| Outgrower parchment in | In | Customer | **Outgrower Intake** → Coffee Intake |
| Clean coffee out | Out | Customer | **Dispatch** → Delivery Note |

Direction is about the bridge, not the farm. For internal moves the truck arrives
loaded, so heavier first.

### 6.2 DocType **Coffee Weighbridge Allocation** (submittable, one active per ticket)
- `ticket`, `load_type`, `handler`, `net_kg`, `allocated_kg`, `difference_kg`, `posting_date`
- child rows: `target_doctype`/`target_name`, `row_ref`, `coffee_type`/`parchment_type`,
  `item`, `qty_kg`, `warehouse`, `bags`
- Validation: |Σ qty − net| ≤ `Coffee Settings.weighbridge_tolerance_kg` (default 5).
  Exception: Dispatch (§6.3).
- Roles: **Coffee Harvest Manager** and **Coffee Receiver** create and submit. Cancel
  reverses the handler's effect while the target is still in an editable state;
  otherwise cancel is refused with the reason.

### 6.3 Handlers
**Rule:** allocation fills drafts and moves workflow. The existing documents keep
posting the stock, using the ticket kg.

- **Cherry Intake → Harvest Pickup** (one ticket ↔ one or more pickups; one trip per
  pickup).
  - The allocator picks same-day pickups in Draft or Pending Weigh Approval. Net is
    split across their block rows by bucket share (editable, rounded to whole kg,
    last row takes the remainder).
  - Submit writes `weight_kg`, sets the new `weighbridge_ticket` on the pickup, and
    moves it to **Weighed**. The ticket is the weight approval, so a Pending pickup
    skips "Approve Weight". This is done through a new workflow transition "Weigh
    by Ticket" allowed to Coffee Harvest Manager and Coffee Receiver, from both
    Draft and Pending Weigh Approval.
  - **Receive change:** when a pickup has `weighbridge_ticket`, `receive_pickup`
    moves the **ticket net kg** into stock with **no bucket scaling**. The bridge
    weighed what arrived. Bucket counts are still recorded and the variance is shown.
    Pickups without a ticket keep today's behaviour.
  - Cancel (pickup still Weighed): clear the weights and ticket link, and go back to
    Draft through a new transition "Unweigh" (system and manager only).
  - "Cherry → drying tables" also writes the ticket net into the linked Drying
    Assignment's `total_initial_weight_kg` once that DA exists. It fills the
    initial-weight gap from the stock audit.
- **Drying Removal → Drying Assignment.** The allocator picks an In-Progress DA. Rows
  give coffee type (P1…Honey) and kg to a target bin, written into `type_removals`
  (or `full_batch_*` when the removal mode is Full Batch). Submitting the DA stays
  human and posts the repack from `stock-rework`.
- **Internal Intake → Coffee Intake.** This creates a draft intake with `is_internal`=1
  and items (parchment type, kg, source bin). `sales_order` is required by Coffee
  Intake, so the allocation form asks for it, filtered to open orders. Submitting
  the intake stays human.
- **Outgrower Intake → Coffee Intake.** Same as above, with customer = ticket party,
  and the Sales Order filtered to that customer.
- **Dispatch → Delivery Note.**
  - The allocator picks a draft DN, or makes one from a Sales Order, for the ticket's
    customer. Rows give grade item and bags.
  - DN qty stays **bag-based** (coffee `calculate_item_weights`: bags × 60 + pockets).
    The bridge **verifies** the load rather than overwriting the qty.
  - The allocation stores ticket net vs DN kg and the difference. Over a separate
    `dispatch_tolerance_pct` (default 2 %) it needs a reason.
  - Sets the `weighbridge_ticket` custom field on the DN.

### 6.4 Coffee section
- **Workspace "Coffee Weighbridge"** plus sidebar `coffee_weighbridge.json`, following
  the nursery pattern. Links: To allocate, Allocations, Tickets, Load Types,
  Weighbridges, Summary, Dashboard.
- **Dashboard `/coffee-weighbridge`**, Upande theme like /coffee-nursery:
  - bridge sync health (last seen, tickets waiting on the PC);
  - **to-allocate queue** (oldest first, one-click Allocate);
  - today and this week, kg by load type;
  - stage flow (cherry in → tables → bins → dry mill → out) with weighed kg per stage;
  - allocation differences and voided-after-allocation flags;
  - cherry ticket kg vs bucket count per pickup;
  - clean out vs DN kg.

## 7. Testing
- **PC app:**
  - pytest for the frame parser, stability, the direction rule, one-waiting-per-vehicle,
    the number given at completion, the outbox being written in the same transaction,
    and idempotent re-send;
  - simulator run against webstore.localhost (`http://webstore.localhost:8012`)
    including a forced offline period;
  - build the `.exe` on Windows (later, on the weighbridge PC or any Windows box; this
    Linux bench can't build it, so it runs here from source).
- **ERP:**
  - unit tests for push idempotency, the frame check, party resolution, the
    allocation tolerance, each handler's submit and cancel, Receive using ticket kg,
    and import Not Required;
  - E2E as the real roles (Weighbridge Device API user; Coffee Receiver allocating),
    not Administrator.
- **Print:** A5 in the WebView print and in the ERP PDF.

## 8. Calls I made (for review)
- PC stack: Python + pywebview/WebView2 + SQLite + PyInstaller. Data in %LOCALAPPDATA%.
- Ticket numbers given locally at completion, so there are no gaps.
- Waiting vehicles stay on the PC; only finished tickets, voids and audit rows sync.
- A ticket counts as the weight approval for cherry. Receive uses ticket kg with no
  bucket scaling when a ticket is linked.
- Dispatch: the bridge verifies the bag-based DN qty, it doesn't replace it.
- Coffee Intake from a ticket: the allocator picks the Sales Order.
- V3 history imports as Not Required. Only PC-app tickets after `allocate_from` queue.
- Unmatched party names are kept as text and resolved at allocation.
- A void synced after allocation is flagged for a human, not auto-reversed.

## 9. Left to the builder
Field names and layouts, colours within the Upande theme, dashboard charts, the
retry/backoff numbers, and the exact WebView print CSS.
