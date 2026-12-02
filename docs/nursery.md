# Coffee nursery

Module: Coffee Production. Desk: the **Coffee Production** tile (animated, `public/images/upande-coffee-production-logo.svg`) opens the Coffee Production workspace (Custom HTML Block "Coffee Production Navigation": Nursery live; Crop Nutrition Planning, Scouting and Production listed as coming soon; own sidebar `workspace_sidebar/coffee_production.json`). The old Coffee Nursery tile is retired by `desk.RETIRED`. Nursery workspace (Custom HTML Block "Nursery Navigation", a fixture, fed by `nursery.workspace_summary`) and its own Workspace Sidebar (`upande_coffee/workspace_sidebar/coffee_nursery.json`). Dashboard: `/coffee-nursery`. Full walkthrough and demo script: `nursery-guide.md`.

## Records

| DocType | What it holds |
|---|---|
| Coffee Nursery Settings | Capacity (300,000), CSR / infilling / external sale shares (must add up to 100%), step timings, water per 1,000 seedlings, sick bed alert % |
| Nursery Bed | Seed bed, potting bed, hardening, sick bed, quarantine; section, size, capacity |
| Seed Consignment | Seed order per variety: expected vs actual arrival (days late + reason), kg, est. seeds, germination test, cost, seeds bedded / left |
| Nursery Lot | One variety bedded on one bed from one consignment. Step plan (arrival → preparation → bedding → germination → potting → maintenance → hardening → ready) with planned / done dates and days late; counts (bedded, germinated, potted typed in; sick bed, quarantine, losses, dispatched, healthy worked out); germination / success / failure rate |
| Nursery Daily Check (submit) | Per bed and lot: pests, disease, severity, action; water needed vs applied; weeds; losses and moves to sick bed / quarantine. Submitting writes the moves onto the lot; cancelling takes them off |
| Nursery Monthly Review (submit) | Labour by activity (man-days × rate), fertiliser / manure / chemicals applied, stage of development per lot (height, leaf pairs, healthy count). One per month |
| Nursery Purchase | Simple purchase log (seeds, fertiliser, manure, polythene, river sand, tubes, shade nets, tools…), outside ERPNext stock |
| Seedling Reservation | Pre-order for CSR, infilling (block) or external sale (customer, price, deposit). Flags when a purpose goes over its share of capacity |
| Seedling Dispatch (submit) | Seedlings out of one or more lots, optionally against a reservation; cannot take more than a lot's healthy plants |

Planned step dates are laid out from the lot's planned seed arrival (the consignment's expected arrival) using the settings timings, so a late consignment shows as days late on every later step. The dashboard's "Where the days are lost" chart counts only the days each step added.

## Demo data (bench only)

    bench --site webstore.localhost execute upande_coffee.dev.nursery_demo.run    # wipes and reloads every nursery record
    bench --site webstore.localhost execute upande_coffee.dev.nursery_demo.clear

Refuses to run outside webstore.localhost / webstore-test.localhost / kaitet.local.

## Permissions

System Manager and Coffee Harvest Manager: full. Coffee Harvest User: create / edit / submit, no delete or cancel.
