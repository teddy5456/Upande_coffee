# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""Demo data for the coffee nursery, for a bench site only.

	bench --site webstore.localhost execute upande_coffee.dev.nursery_demo.run
	bench --site webstore.localhost execute upande_coffee.dev.nursery_demo.clear

`run` clears every nursery record first, so it is never allowed on a real site.
"""

import random

import frappe
from frappe.utils import add_days, add_months, get_first_day, getdate, nowdate

from upande_coffee.coffee_production.nursery import STEP_STAGE, STEPS, daily_check_rows, step_offsets

ALLOWED = ("webstore.localhost", "webstore-test.localhost", "kaitet.local")
DOCTYPES = [
	"Seedling Dispatch",
	"Seedling Reservation",
	"Nursery Daily Check",
	"Nursery Monthly Review",
	"Nursery Lot",
	"Seed Consignment",
	"Nursery Purchase",
	"Nursery Bed",
]
VARIETIES = ["Batian", "Ruiru 11", "SL28", "SL34", "K7"]


def _guard():
	if frappe.local.site not in ALLOWED:
		frappe.throw(f"nursery_demo only runs on {', '.join(ALLOWED)}")


def clear():
	_guard()
	for dt in DOCTYPES:
		meta = frappe.get_meta(dt)
		for name in frappe.get_all(dt, pluck="name"):
			if meta.is_submittable:
				frappe.db.set_value(dt, name, "docstatus", 2, update_modified=False)
			for t in meta.get_table_fields():
				frappe.db.delete(t.options, {"parent": name, "parenttype": dt})
			frappe.db.delete(dt, {"name": name})
	frappe.db.commit()


def run():
	_guard()
	random.seed(7)
	clear()
	today = getdate(nowdate())

	s = frappe.get_doc("Coffee Nursery Settings")
	s.update({
		"capacity": 300000, "season_label": "2026/27", "csr_pct": 10, "infilling_pct": 40,
		"external_pct": 50, "external_price": 45, "days_seed_prep": 2, "days_prep_to_bedding": 3,
		"days_to_germination": 45, "days_germination_to_potting": 20, "days_potting_to_hardening": 150,
		"days_hardening_to_ready": 30, "water_l_per_1000": 60, "sick_bed_alert_pct": 5,
	})
	s.save()
	frappe.clear_document_cache("Coffee Nursery Settings", "Coffee Nursery Settings")

	for v in VARIETIES:
		if not frappe.db.exists("Coffee Variety Protocol", v):
			frappe.get_doc({"doctype": "Coffee Variety Protocol", "variety_name": v,
			                "disease_resistant": 1 if v in ("Batian", "Ruiru 11") else 0}).insert()

	beds = []
	for i in range(1, 7):
		beds.append(("SB-%02d" % i, "Seed Bed", "Germination shade", 20000, 20, 1.2))
	for i in range(1, 11):
		beds.append(("PB-%02d" % i, "Potting Bed", "Potting shade A" if i <= 5 else "Potting shade B", 30000, 30, 1.5))
	beds += [("HB-01", "Hardening", "Hardening yard", 60000, 60, 1.5),
	         ("HB-02", "Hardening", "Hardening yard", 60000, 60, 1.5),
	         ("SICK-1", "Sick Bed", "Isolation", 4000, 10, 1.2),
	         ("QUAR-1", "Quarantine", "Isolation", 3000, 8, 1.2)]
	for code, bt, sec, cap, ln, wd in beds:
		frappe.get_doc({"doctype": "Nursery Bed", "bed_code": code, "bed_type": bt, "section": sec,
		                "capacity": cap, "length_m": ln, "width_m": wd}).insert()

	# purchases (seed purchases are linked to consignments below)
	pur = [
		("Fertiliser", "DAP 50kg", 6, "bag", 3800), ("Fertiliser", "CAN 50kg", 4, "bag", 3200),
		("Fertiliser", "Foliar feed (Easygro)", 10, "litre", 950), ("Manure", "Well-rotted cattle manure", 8, "tonne", 4500),
		("Clear Polythene", "Clear polythene 1000g", 3, "roll", 14500), ("River Sand", "River sand", 4, "lorry", 18000),
		("Forest Soil", "Forest top soil", 3, "lorry", 15000), ("Potting Tubes", "Potting tubes 4x8in", 120000, "pc", 1.6),
		("Shade Nets", "Shade net 55%", 4, "roll", 21000), ("Wheelbarrow", "Wheelbarrow", 4, "pc", 6500),
		("Spades", "Spade", 10, "pc", 850), ("Tools", "Watering can 15L", 12, "pc", 900),
		("Tools", "Hosepipe 1in 100m", 2, "roll", 9800), ("Grafting Materials", "Grafting tape", 30, "roll", 350),
		("Chemicals", "Copper fungicide 1kg", 12, "kg", 1200), ("Chemicals", "Insecticide 1L", 6, "litre", 2400),
	]
	suppliers = ["Kitale Agrovet", "Farmers Choice Agrovet", "Endebess Hardware", "Trans-Nzoia Sand Co."]
	start = add_months(get_first_day(today), -10)
	for m in range(11):
		month = add_months(start, m)
		for _ in range(random.randint(1, 3)):
			picks = random.sample(pur, random.randint(1, 4))
			items = []
			for cat, item, qty, uom, rate in picks:
				q = qty if cat == "Potting Tubes" else max(1, round(qty * random.uniform(0.4, 1.2)))
				if cat == "Potting Tubes":
					q = random.choice([40000, 60000, 80000])
				items.append({"category": cat, "item": item, "qty": q, "uom": uom, "rate": rate})
			d = add_days(month, random.randint(0, 27))
			if d > today:
				continue
			frappe.get_doc({"doctype": "Nursery Purchase", "purchase_date": d, "supplier": random.choice(suppliers),
			                "reference": f"INV-{random.randint(1000, 9999)}", "items": items}).insert()

	# seed consignments: (variety, kg, expected, arrived, reason)
	cons_spec = [
		("Batian", 18, "2026-02-10", "2026-02-12", ""),
		("Ruiru 11", 22, "2026-03-01", "2026-03-24", "CRI out of Ruiru 11 seed; waited for the next lot"),
		("SL28", 12, "2026-05-15", "2026-05-16", ""),
		("Batian", 20, "2026-07-01", "2026-07-21", "Payment approval delayed the order"),
		("SL34", 8, "2026-09-05", "2026-09-09", ""),
		("K7", 6, "2026-10-01", "2026-10-02", ""),
		("Ruiru 11", 15, "2026-12-10", None, ""),
	]
	cons = []
	for v, kg, exp, arr, why in cons_spec:
		p = frappe.get_doc({"doctype": "Nursery Purchase", "purchase_date": add_days(exp, -30),
		                    "supplier": "Coffee Research Institute", "reference": f"CRI-{random.randint(100, 999)}",
		                    "items": [{"category": "Seeds", "item": f"{v} seed", "qty": kg, "uom": "kg", "rate": 7500}]})
		p.insert()
		c = frappe.get_doc({"doctype": "Seed Consignment", "variety": v, "supplier": "Coffee Research Institute",
		                    "qty_kg": kg, "seeds_per_kg": 3500, "order_date": add_days(exp, -30),
		                    "expected_arrival": exp, "arrival_date": arr, "delay_reason": why,
		                    "germination_test_pct": random.choice([82, 85, 88, 90]), "cost": kg * 7500,
		                    "purchase": p.name})
		c.insert()
		cons.append(c)

	offsets = step_offsets()
	seed_beds = [b[0] for b in beds if b[1] == "Seed Bed"]
	pot_beds = [b[0] for b in beds if b[1] == "Potting Bed"]
	hard_beds = ["HB-01", "HB-02"]
	lots = []
	k = 0
	for c in cons:
		if not c.arrival_date:
			continue
		split = 2 if c.est_seeds > 50000 else 1
		for part in range(split):
			sown = int(c.est_seeds / split * random.uniform(0.92, 0.98))
			bed = seed_beds[k % len(seed_beds)]
			pbed = pot_beds[(2 * k) % len(pot_beds)]
			k += 1
			lot = frappe.get_doc({"doctype": "Nursery Lot", "bed": bed, "variety": c.variety,
			                      "consignment": c.name, "planned_start": c.expected_arrival,
			                      "seeds_sown": sown, "potting_bed": pbed,
			                      "intended_use": random.choice(["Mixed", "Mixed", "Infilling", "External Sale"])})
			actual = getdate(c.arrival_date)
			slip = 0
			germ_pct = random.uniform(0.74, 0.9)
			pot_pct = random.uniform(0.9, 0.97)
			prev = getdate(c.arrival_date)
			for step in STEPS:
				gap = offsets[step] - (offsets[STEPS[STEPS.index(step) - 1]] if step != "Seed Arrival" else 0)
				slip = random.choice([0, 0, 0, 1, 2, 3, 5]) if step not in ("Seed Arrival",) else 0
				actual = add_days(prev, gap + slip) if step != "Seed Arrival" else getdate(c.arrival_date)
				if actual > today:
					break
				row = {"step": step, "actual_date": actual}
				lot.append("steps", row)
				prev = actual
				if step == "Germination":
					lot.germinated = int(sown * germ_pct)
				if step == "Potting":
					lot.potted = int(lot.germinated * pot_pct)
					if getdate(actual) < add_days(today, -30) and random.random() < 0.6:
						pass
			lot.insert()
			# hardening lots stand in the hardening yard
			if lot.stage in ("Hardening", "Ready"):
				lot.db_set("potting_bed", hard_beds[k % 2])
			lots.append(lot.name)

	# reservations
	customers = frappe.get_all("Customer", pluck="name", limit=6)
	res = [
		("CSR", "Kaitet Primary School", None, 2500, None, "2026-12-15"),
		("CSR", "Endebess Women Coffee Group", None, 6000, "Batian", "2027-01-20"),
		("CSR", "Kapsara Youth Farmers", None, 4000, None, "2027-03-01"),
		("Infilling", "Block 3 gaps", None, 12000, "Batian", "2026-12-20"),
		("Infilling", "Block 7 gaps", None, 9000, "Ruiru 11", "2027-01-10"),
		("Infilling", "Block 11 replant", None, 30000, "SL28", "2027-03-15"),
		("Infilling", "Block 14 gaps", None, 7000, None, "2027-02-01"),
		("External Sale", "Chepchoina outgrowers", customers[0] if customers else None, 20000, "Batian", "2026-12-12"),
		("External Sale", "Kitalale estate", customers[1] if len(customers) > 1 else None, 15000, "Ruiru 11", "2027-01-15"),
		("External Sale", "Saboti smallholders", None, 8000, None, "2027-02-10"),
		("External Sale", "Moi's Bridge farmers co-op", None, 25000, "SL28", "2027-04-01"),
	]
	res_names = {}
	for purpose, who, cust, qty, var, wanted in res:
		r = frappe.get_doc({"doctype": "Seedling Reservation", "purpose": purpose, "recipient": who,
		                    "customer": cust, "qty": qty, "variety": var, "wanted_by": wanted,
		                    "reserved_on": add_days(today, -random.randint(10, 80)),
		                    "deposit": qty * 10 if purpose == "External Sale" else 0,
		                    "phone": "07%08d" % random.randint(0, 99999999)})
		r.insert()
		res_names[who] = r.name

	# daily checks, last 60 days
	pests = [("Cutworm", "pest"), ("Aphids", "pest"), ("Leaf miner", "pest"), ("Damping off", "disease"),
	         ("Leaf rust", "disease"), ("Brown eye spot", "disease"), ("Red spider mite", "pest")]
	for back in range(60, 0, -1):
		d = add_days(today, -back)
		rows = daily_check_rows()
		if not rows:
			continue
		doc = frappe.get_doc({"doctype": "Nursery Daily Check", "check_date": d,
		                      "weather": random.choice(["Sunny", "Sunny", "Cloudy", "Rainy", "Hot"]),
		                      "checked_by": "Administrator"})
		for r in rows:
			row = dict(r)
			rainy = doc.weather == "Rainy"
			row["water_applied_l"] = round(r["water_required_l"] * (0.2 if rainy else random.uniform(0.75, 1.05)), 1)
			row["soil_moisture"] = "Wet" if rainy else random.choice(["Moist", "Moist", "Dry"])
			row["weed_level"] = random.choice(["None", "None", "Light", "Light", "Moderate", "Heavy"])
			row["weeded"] = 1 if row["weed_level"] in ("Moderate", "Heavy") and random.random() < 0.6 else 0
			if r.get("lot") and random.random() < 0.08:
				what, kind = random.choice(pests)
				row.update({"pests_found": kind == "pest", "diseases_found": kind == "disease",
				            "pest_disease": what, "severity": random.choice(["Low", "Low", "Medium", "High"]),
				            "plants_affected": random.randint(20, 400),
				            "action_taken": "Sprayed" if kind == "pest" else "Copper spray, isolated affected plants"})
				healthy = frappe.db.get_value("Nursery Lot", r["lot"], "healthy") or 0
				if healthy > 2000:
					if kind == "disease":
						row["to_sick_bed"] = random.randint(10, 120)
						if row["severity"] == "High":
							row["to_quarantine"] = random.randint(5, 60)
					row["losses"] = random.randint(0, 40)
			elif r.get("lot") and random.random() < 0.15:
				healthy = frappe.db.get_value("Nursery Lot", r["lot"], "healthy") or 0
				if healthy > 500:
					row["losses"] = random.randint(1, 15)
			doc.append("beds", row)
		doc.insert()
		doc.submit()
		# some sick plants recover / die weekly
		if back % 7 == 0:
			for name in lots:
				lot = frappe.get_doc("Nursery Lot", name)
				if lot.in_sick_bed > 20:
					rec = int(lot.in_sick_bed * 0.5)
					die = int(lot.in_sick_bed * 0.2)
					lot.append("movements", {"date": d, "movement": "Sick Bed Recovered", "qty": rec, "cause": "Recovered"})
					lot.append("movements", {"date": d, "movement": "Loss", "from_area": "Sick Bed", "qty": die, "cause": "Did not recover"})
				if lot.in_quarantine > 10:
					lot.append("movements", {"date": d, "movement": "Quarantine Released", "qty": int(lot.in_quarantine * 0.4), "cause": "Cleared"})
				lot.save()

	# monthly reviews
	for m in range(6, 0, -1):
		month = add_months(get_first_day(today), -m)
		labour = []
		for act, md in (("Bed Preparation", 6), ("Seed Bedding", 4), ("Potting", 30), ("Weeding", 40),
		                ("Watering", 60), ("Spraying", 8), ("Fertiliser Application", 6), ("Hardening", 10),
		                ("Dispatch", 5)):
			n = round(md * random.uniform(0.5, 1.4), 1)
			labour.append({"activity": act, "workers": max(1, int(n / 20)), "man_days": n, "rate": 450})
		fert = [
			{"product": "DAP", "input_type": "Fertiliser", "qty": random.randint(1, 4), "uom": "bag", "cost": 3800 * 2},
			{"product": "Easygro foliar", "input_type": "Foliar Feed", "qty": random.randint(3, 8), "uom": "litre", "cost": 950 * 5},
			{"product": "Cattle manure", "input_type": "Manure", "qty": random.randint(1, 3), "uom": "tonne", "cost": 4500 * 2},
			{"product": "Copper fungicide", "input_type": "Fungicide", "qty": random.randint(1, 4), "uom": "kg", "cost": 1200 * 2},
		]
		rev = frappe.get_doc({"doctype": "Nursery Monthly Review", "month": month, "labour": labour,
		                      "fertiliser": fert, "reviewed_by": "Administrator"})
		for name in lots:
			l = frappe.db.get_value("Nursery Lot", name, ["variety", "stage", "healthy", "potting_date",
			                                             "bedding_date"], as_dict=True)
			if not l.bedding_date or getdate(l.bedding_date) > add_months(month, 1):
				continue
			end = add_days(add_months(month, 1), -1)
			age = (getdate(end) - getdate(l.bedding_date)).days
			done = frappe.db.sql(
				"""select step from `tabNursery Lot Step` where parent=%s and actual_date<=%s
				order by idx desc limit 1""", (name, end))
			stage = STEP_STAGE[done[0][0]] if done else "Planned"
			rev.append("development", {"lot": name, "stage": stage, "healthy_count": l.healthy,
			                           "leaf_pairs": max(0, round((age - 60) / 21, 1)),
			                           "height_cm": max(0, round((age - 50) * 0.13, 1))})
		rev.insert()
		rev.submit()

	# dispatches from ready / hardening lots
	ready = frappe.get_all("Nursery Lot", filters={"stage": ["in", ["Ready", "Hardening"]], "healthy": [">", 1000]},
	                       fields=["name", "variety", "healthy"])
	plan = [("CSR", "Kaitet Primary School", 1500), ("Infilling", "Block 3 gaps", 8000),
	        ("External Sale", "Chepchoina outgrowers", 12000), ("CSR", "Endebess Women Coffee Group", 2000)]
	for i, (purpose, who, qty) in enumerate(plan):
		rname = res_names[who]
		want = frappe.db.get_value("Seedling Reservation", rname, "variety")
		src = [l for l in ready if (not want or l.variety == want)]
		if not src:
			continue
		lot = src[0]
		have = frappe.db.get_value("Nursery Lot", lot.name, "healthy")
		q = min(qty, have - 100)
		if q <= 0:
			continue
		d = frappe.get_doc({"doctype": "Seedling Dispatch", "dispatch_date": add_days(today, -(20 - i * 4)),
		                    "purpose": purpose, "reservation": rname, "vehicle": "KDA 123X", "driver": "Kiprono",
		                    "received_by": who, "items": [{"lot": lot.name, "qty": q}]})
		d.insert()
		d.submit()

	frappe.db.commit()
	print({dt: frappe.db.count(dt) for dt in DOCTYPES})
