# Final Quality Analysis Report (coffee cupping): design

Date: 2026-12-17 · App: upande_coffee · Site: kaitet-group.upande.com (v16), built for the next deploy (no live stand-in)

## Intent

Endebess Coffee's quality team fills a paper "Final Quality Analysis Report" for each milled outturn:
how the green beans look, how they roast, how they cup, a CBK class for green / roast / cup and
for each grade, comments and two signatures. This puts that form in the system, next to the outturn
it describes, so the class per grade is on record, printable in the paper's layout, and searchable
(outturn, grower, coffee year, date, cup quality). The Cupping Marks Allocation Guide (mark →
score → CBK class → quality → cup description) becomes reference data the form reads from.

## Goals

- One report per Outturn Statement, opened from the Outturn Journey (step 3, Milling) where the
  statement is made.
- A "Quality" page in the coffee dashboard side menu: list with filters, and the read-only guide.
- The form reads like the paper: header; Green / Roast / Cup side by side (stacked on a phone);
  quality summary; grade grid; comments; sign-off. Print format matches the paper layout.
- Option lists and the marks guide are editable in the desk by the quality team, no deploy.
- Picking a CBK class shows its quality and cup description inline ("4 → FAQ · MBLMA").
- Warning (never a block) when the cup quality label disagrees with the cup quality class.
- Lookup helpers mark → band and class → band, with unit tests on every band edge.

## Non-goals

- No scoring per attribute (no SCA-style 100-point sheet): the form records classes, as the paper does.
- No price or contract effect: the report does not change bookings, invoices or dispatch.
- No mobile-app screen in this pass (the Expo apps are separate repos).
- Not built on ERPNext Quality Inspection: its parameter model holds one reading per parameter and
  cannot carry multi-select defects or a class per grade. The existing "Coffee Cupping" template
  (single Cup Score, never used on live) is left alone.

## Anti-goals (would make it a failure even if it works)

- Blocking an outturn, a dispatch or an invoice because a report is missing or "disagrees".
- Option lists or bands hard-coded in Python/JS so the quality team needs a developer to add a taint.
- A second outturn or grower record: the report links to the existing Outturn Statement.

## Approaches considered

1. **New submittable doctype + two editable seed lists (chosen).** "Coffee Quality Analysis" linked
   to Outturn Statement; option values in "Cupping Option" (list + value), the guide in "Cupping
   Marks Band". Edits in the desk, history by amend, print format in the app.
2. ERPNext Quality Inspection with a richer template: rejected, see Non-goals.
3. New doctype with options in a JSON file: simplest, but every list change needs a deploy; rejected
   by the user ("editable lists in the desk").

## Decisions taken with the user

- Placement: Journey step 3 (Milling), per outturn statement, plus a "Quality" side-menu page.
- Built for the next deploy only.
- Option lists + guide editable in the desk.
- One report per outturn; a re-cup cancels and amends (keeps history), like the Outturn Statement.
- Submit locks it: "Checked by" submits; fixing means cancel + amend.
- Normal outturns only: Super Outturns (several growers, often no outturn number) get no report and
  no journey button for now; the link filter allows only `outturn_type = Normal`, submitted.
- No new role: Coffee Harvest Manager (and System Manager) make, edit and submit reports and edit the
  option lists and guide; other coffee roles read. Two people: on submit, the submitter must not be
  the `cupped_by` user (refused with a clear message). `checked_by` = the submitter.

## Data model

### Cupping Option (new, not submittable; the editable option lists)

| field | type | notes |
|---|---|---|
| option_list | Select | Crop Type, Size, Colour, Green Defect, Roast Type, Centre Cut, Roast Defect, Acidity, Body, Taint, Flavour Aroma, Cup Quality Label |
| value | Data, reqd | as printed on the form |
| sort_order | Int | order on the form |
| disabled | Check | hides it from new reports, old reports keep it |

Name: `{option_list}-{value}` (unique per list). Seeded with every value in the brief, in its order.
`option_list` is a Select because the form's sections are fixed in code; values are free.

### Seed values (from the user's brief, in order)

| option_list | values |
|---|---|
| Crop Type | Late Crop, Early Crop |
| Size | Very Bold, Bold, Medium Bold, Medium, Medium Mixed, Small, Very Small |
| Colour | Bluish, Brownish, Brownish Green, Brownish Grey Green, Greenish, Greyish Blue, Greyish Green, Whitish |
| Green Defect | Ambers, Blacks, Coated, Diseased, Foxy, Green Water Damages, Heavily Coated, Immatures, Insect Damaged, Pulper Damages, Ragged, Severe Insect Damaged, Shrivelled, Slightly Coated, Sours, Stinker, Unevenly Dried |
| Roast Type | Brilliant, Bright, Ordinary, Dullish, Dull |
| Centre Cut | White, Normal, Brownish |
| Roast Defect | Open, Softs, Pales |
| Acidity | Pointed, Medium, Light Medium, Light, Lacking, Very Light, Sharp |
| Body | Full, Medium, Light Medium, Light, Harsh, Lacking |
| Taint | Earthy, Slightly Fermented, Fermented, Strongly Fermented, Foul, Grassy, Musty, Onion, Sourish, Woody |
| Flavour Aroma | Blackcurrant, Butter, Chocolate, Floral, Fruity, Honeyed, Lemon, Roasted Nuts, Spicy, Vanilla |
| Cup Quality Label | Fair To Good, Fully FAQ, FAQ, FAQ Minus, Grinders Plus, Grinder, Low Grinder, Clean Mbuni, Unclean Mbuni |

Guide (Cupping Marks Band), top first:

| score | marks | CBK class | quality | cup description |
|---|---|---|---|---|
| B | 8.1 – 8.5 | 3 | TOP | Good Acidity Good Body cup |
| B/C | 7.6 – 8.0 | 3- | FAQ++ | Medium to Good Body Acidity |
| C+ | 7.0 – 7.5 | 4+ | FAQ+ | MBA (Medium Body Acidity) |
| C | 6.5 – 6.9 | 4 | FAQ | MBLMA / LMBMA (Medium Body Light Medium Acidity) |
| C/D | 6.0 – 6.4 | 4- | ABOUT FAQ | LMBA (Light Medium Body Acidity) |
| D+ | 5.0 – 5.9 | 5+ | ABOVE FAQ- (Minus) | LBA (Light Body and Acidity) |
| D | 4.5 – 4.9 | 5 | FAQ- (Minus) | LBA (Light Body and Acidity) |
| D- | 4.0 – 4.4 | 5- | BELOW FAQ- (Minus) | FAIR |
| D= | 3.5 – 3.9 | 6++ | GRINDER ++ (Plus Plus) | ABOUT FAIR |
| E++ | 3.1 – 3.4 | 6++ | GRINDER ++ (Plus Plus) | ABOUT FAIR |
| E+ | 2.6 – 3.0 | 6+ | GRINDER + (Plus) | FAIR |
| E | 2.0 – 2.5 | 6 | GRINDER | POOR TO FAIR |
| E- | 1.1 – 1.9 | 6- | GRINDER - (Minus) | POOR TO FAIR |
| E= | 0 – 1.0 | 7 | GRINDER = (Minus) | POOR |

### Cupping Marks Band (new, not submittable; the guide)

| field | type | notes |
|---|---|---|
| score | Data, reqd | B, B/C, C+ … E= |
| mark_from, mark_to | Float | 8.1 – 8.5 … 0 – 1.0 |
| cbk_class | Data, reqd | 3, 3-, 4+ … 7 (not unique: D= and E++ are both 6++) |
| quality | Data | TOP, FAQ++ … |
| cup_description | Data | Good Acidity Good Body cup … |
| matching_cup_labels | Table MultiSelect → Cupping Option Item | Cup Quality Labels that agree with this class (drives the warning) |
| sort_order | Int | guide order, top band first |

Named by `score`. Seeded with the 14 rows of the guide. `matching_cup_labels` is seeded with a first
mapping (see "Builder's calls") for the quality team to correct in the desk.

### Cupping Option Item (new child table)

One Link field `option` → Cupping Option. Reused by every multi-select on the report and by
`matching_cup_labels`.

### Coffee Quality Analysis (new, submittable, the report)

Naming: `QA-{outturn_no}` (amended: `QA-12EM0006-1`, Frappe's amend naming). Track changes on.

Header
- `outturn_statement` Link → Outturn Statement, reqd, only submitted statements.
- `outturn_no` Data, reqd, fetch from `outturn_statement.outturn_number`.
- `serial_no` Data.
- `date_cupped` Date, reqd, default today.
- `grower_name_code` Data, reqd, fetch_if_empty from `outturn_statement.grower` (staff may type a code).
- `coffee_year` Data, default from the Coffee Season covering `date_cupped` (e.g. "2026/27"); editable.
- `crop_type` Link → Cupping Option (list Crop Type).

Green: `size`, `colour` Link → Cupping Option; `green_defects` Table MultiSelect.
Roast: `roast_type`, `centre_cut` Link; `roast_defects` Table MultiSelect.
Cup: `acidity`, `body` Link; `taints`, `flavour_aroma` Table MultiSelect; `cup_quality_label` Link.
Each Link is filtered to its own list (`get_query` by `option_list`, not disabled).

Quality summary: `green_quality`, `roast_quality`, `cup_quality` Data (a CBK class).
Grades: `grades` Table → Coffee Quality Analysis Grade (`grade` Data, read only; `cbk_class` Data),
prefilled with the 15 grades in the paper's order (AA, AB, PB, C, E, TT, T, HE, UG, UG1, UG2, UG3,
SB, MH, ML). Blank `cbk_class` = not present (prints "—"). Grades the statement actually milled are
marked so the form can highlight them (`on_statement` Check, read only).

Footer: `comments` Small Text; `cupped_by` Link → User (default: creator); `checked_by` Link → User
(set to the submitter on submit).

### Validation (server)

- outturn_statement, outturn_no, date_cupped, grower_name_code required.
- The statement must be submitted and `outturn_type = Normal`.
- On submit: session user ≠ cupped_by, else refused ("The report must be checked by someone other than
  the cupper").
- Every class (green/roast/cup quality, each grade) is blank or a `cbk_class` in Cupping Marks Band.
- One live report per outturn statement: a second non-cancelled report is refused with a link to the
  existing one (amendments of a cancelled one are allowed).
- Cup label vs class: if `cup_quality_label` is set, `cup_quality` is set, and no band with that class
  lists the label in `matching_cup_labels`, add a non-blocking warning (msgprint, orange) on save.

## Lookup helpers (`upande_coffee/quality/cupping.py`)

- `bands()`: all Cupping Marks Band rows sorted by `mark_from` desc (request-cached).
- `band_for_mark(mark)`: mark is a float in [0, 8.5], else `None` (out of range, not an error).
  Returns the highest band whose `mark_from <= mark` (lower bound inclusive; gaps such as 7.55 fall
  to the band below the next bound: 7.55 → C+). 8.5 → B, 0 → E=.
- `band_for_class(cls)`: first band in guide order whose `cbk_class == cls`, else `None`.
  `# TODO(quality team): D= and E++ both print class 6++ on the guide; confirm which applies.`
- `classes()`: distinct classes in guide order (for pickers and validation).
Whitelisted wrappers for the UI: `get_guide()` (bands + option lists in one call), `lookup_mark(mark)`.

## UI

### Journey (coffee-dashboard.html, step 3 Milling)

Each outturn statement row gets a chip and a button:
"Not cupped" + "Quality report" (opens a new report for that statement) · "Draft" + "Open" ·
"Done" + "View" / "Print". Only submitted statements can be cupped. Same full-screen popup pattern as
the Dispatch editor (`.dxm`): edit and preview tabs, save draft, submit ("Checked: submit"), PDF.

### Quality page (new side-menu item "Quality", view `quality`)

- Tabs: Reports · Cupping Marks Guide.
- Reports: filters outturn no., grower, coffee year, date from/to, cup quality; table with outturn,
  grower, date cupped, green/roast/cup class, cup label, status; row opens the popup.
- Guide: the 14 bands as a read-only table; a "mark → band" box to try a mark.

### Form layout (popup and desk)

Header row; three columns Green | Roast | Cup (stacked under 900 px); single selects as pill radios,
multi-selects as checkbox groups; quality summary as three class pickers each with the inline
"4 → FAQ · MBLMA" hint; grade grid as a 5-column grid of class pickers (grade, class, hint);
comments; sign-off (cupped by / checked by, names shown). The mismatch warning sits under the cup
label. The desk form uses the doctype layout (sections mirror the paper) with the same hint via
the doctype's JS.

### Print format "Final Quality Analysis Report" (standard, module Upande Coffee)

Paper layout: Endebess Coffee logo + title; header grid; three columns with every option printed
and the chosen ones ticked (the paper shows all options); quality summary; grade grid with "—" for
not present; comments; Cupped by / Checked by with names and date. One A4 page.

## Seed data and tests

- Patch `seed_cupping_lists` (post_model_sync) + `after_install`: insert every Cupping Option and
  Cupping Marks Band if missing (never overwrites edits).
- Tests (`upande_coffee/tests/test_cupping.py`, FrappeTestCase, data seeded in setUp):
  - mark → band at 0, 1.0, 1.1, 7.5, 7.55, 7.6, 8.5, each other lower bound, −0.1 and 8.6 (None).
  - class → band for every class; "6++" returns the first of the two; unknown class → None.
  - validation: required fields, bad class refused, blank class allowed, second live report refused,
    mismatch warns but saves.
  - the sample sheet: 12EM0006, 2026-12-16, ELGON, 2026/27, Late Crop, Medium / Brownish Grey Green /
    Ambers, Blacks, Diseased, Immatures, Ragged, Slightly Coated; Ordinary / Normal / Pales; Medium /
    Light Medium / Chocolate, Floral / FAQ; green 4, roast 4, cup 4; AA 4, AB 4, PB 4, C 4-, TT 1,
    UG 5, the rest not present; comment "Medium acidity, light medium body. 4 FAQ". Saved, submitted,
    printed (print has "4 → FAQ", "—" for E). Also a dev script to create it on webstore.localhost.

## Builder's calls (made by me, for the user to check)

- Doctype names: Coffee Quality Analysis, Coffee Quality Analysis Grade, Cupping Option, Cupping
  Option Item, Cupping Marks Band.
- First label ↔ class mapping for the warning (editable): 3, 3- → Fair To Good, Fully FAQ; 4+ →
  Fully FAQ, FAQ; 4 → FAQ; 4- → FAQ, FAQ Minus; 5+, 5, 5- → FAQ Minus; 6++, 6+ → Grinders Plus;
  6, 6- → Grinder; 7 → Low Grinder, Clean Mbuni, Unclean Mbuni.
- coffee_year default "YYYY/YY": start year of the Coffee Season whose start/end covers date_cupped,
  else the active season; editable.
- A cancelled Outturn Statement never blocks: Outturn Statement ignores Coffee Quality Analysis links
  on cancel (`ignore_links_on_cancel`), and when the statement is amended, its live report is re-linked
  to the amendment (`outturn_statement` set to the new name, outturn_no unchanged; a comment logs it).
  The report describes the coffee, not the paperwork.

## Left to the builder

File layout inside the app, exact CSS, JS structure inside the dashboard, query details.
