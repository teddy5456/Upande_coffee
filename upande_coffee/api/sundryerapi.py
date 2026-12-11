# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""Sun dryer (solar dryer) monitor: reads the dryer's sensor API.

The API returns one JSON object of readings, each {"value": "<text>", "epoch": <unix s>}:
AIR_TEMPERATURE, AIR_HUMIDITY, LIGHT_INTENSITY, VPD, battery levels, fan/valve
positions, firmware and ids. The address is set in Coffee Settings → Sun Dryer
(never taken from the browser), so this page can only call that one API.

Scaling, as read from the sample of 11 Dec 2026 (confirm with the supplier):
temperature and humidity are sent in tenths (450 = 45.0 °C, 111 = 11.1 %),
battery levels in millivolts (4250 = 4.25 V), light in lux, VPD in kPa."""

import math
import time
from datetime import datetime, timedelta

import frappe
import requests
from frappe import _
from frappe.utils import cint, flt

# key -> (label, group, unit, divide by)
FIELDS = {
	"AIR_TEMPERATURE": ("Air temperature", "climate", "°C", 10),
	"AIR_HUMIDITY": ("Air humidity", "climate", "%", 10),
	"VPD": ("Vapour pressure deficit", "climate", "kPa", 1),
	"LIGHT_INTENSITY": ("Light", "climate", "lux", 1),
	"SOIL_MOISTURE": ("Moisture probe", "climate", "", 1),
	"FAN_POSITION": ("Fan", "control", "", 1),
	"VALVE_POSITION": ("Valve", "control", "", 1),
	"WATER_DISPENSED": ("Water dispensed", "control", "", 1),
	"EVENT": ("Last event code", "control", "", 1),
	"SUBID_ACTUATOR_TRIGGER": ("Actuator trigger", "control", "", 1),
	"SHIELD_BATTERY_LEVEL": ("Controller battery", "device", "V", 1000),
	"SPEAR_BATTERY_LEVEL": ("Sensor probe battery", "device", "V", 1000),
	"SHIELD_FW_VERSION": ("Controller firmware", "device", "", None),
	"SPEAR_FW_VERSION": ("Probe firmware", "device", "", None),
	"SHIELD_ID": ("Controller id", "device", "", None),
	"SPEAR_ID": ("Probe id", "device", "", None),
	"DEVICE TYPE": ("Device type", "device", "", None),
	"STORE_TIMESTAMP": ("Device clock", "device", "", None),
	"SPEAR_DATA": ("Probe raw packet", "raw", "", None),
}
STALE_AFTER_S = 3600


LIMIT_DEFAULTS = {"max_temp": 40.0, "max_humidity": 70.0}
FRESH_S = 30 * 60          # the dryer is "offline" when its newest reading is older
GAP_CAP_S = 15 * 60        # a logged reading counts for at most this long
LOW_BATTERY_V = 3.5


def _settings():
	s = frappe.get_cached_doc("Coffee Settings")
	url = (s.get("sundryer_api_url") or "").strip()
	token = s.get_password("sundryer_api_token", raise_exception=False) if s.get("sundryer_api_token") else None
	return url, token, (s.get("sundryer_name") or "Sun Dryer")


def _limits():
	s = frappe.get_cached_doc("Coffee Settings")
	return {"max_temp": flt(s.get("sundryer_max_temp")) or LIMIT_DEFAULTS["max_temp"],
		"max_humidity": flt(s.get("sundryer_max_humidity")) or LIMIT_DEFAULTS["max_humidity"]}


def vpd_kpa(temp_c, rh):
	"""Vapour pressure deficit from air temperature and relative humidity (Tetens)."""
	if temp_c is None or rh is None:
		return None
	es = 0.6108 * math.exp(17.27 * temp_c / (temp_c + 237.3))
	return round(es * (1 - max(0.0, min(100.0, rh)) / 100), 2)


def _fetch():
	url, token, name = _settings()
	if not url:
		return None, None
	headers = {"Accept": "application/json"}
	if token:
		headers["Authorization"] = token if " " in token else f"Bearer {token}"
	try:
		r = requests.get(url, headers=headers, timeout=10)
		r.raise_for_status()
		return r.json(), None
	except Exception as e:
		return None, _("The sun dryer API did not answer: {0}").format(str(e)[:200])


def _num(rows, key):
	r = next((x for x in rows if x["key"] == key), None)
	return (r["value"] if r and isinstance(r["value"], (int, float)) else None), r


def _record(parsed, name):
	"""Store the climate reading once per device timestamp."""
	temp, tr = _num(parsed["readings"], "AIR_TEMPERATURE")
	rh, _x = _num(parsed["readings"], "AIR_HUMIDITY")
	if temp is None or not tr or not tr["epoch"]:
		return
	epoch = round(tr["epoch"], 1)
	if frappe.db.exists("Sun Dryer Reading", {"dryer": name, "epoch": epoch}):
		return
	light, _x = _num(parsed["readings"], "LIGHT_INTENSITY")
	sb, _x = _num(parsed["readings"], "SHIELD_BATTERY_LEVEL")
	pb, _x = _num(parsed["readings"], "SPEAR_BATTERY_LEVEL")
	fan = next((x for x in parsed["readings"] if x["key"] == "FAN_POSITION"), None)
	frappe.get_doc({"doctype": "Sun Dryer Reading", "dryer": name, "epoch": epoch,
		"reading_time": _local(epoch), "air_temperature": temp, "air_humidity": rh,
		"vpd_kpa": vpd_kpa(temp, rh), "light_lux": light, "fan_on": 1 if fan and str(fan["raw"]) == "1" else 0,
		"shield_battery_v": sb, "spear_battery_v": pb}).insert(ignore_permissions=True)


def _local(epoch):
	from zoneinfo import ZoneInfo

	from frappe.utils import get_system_timezone

	return datetime.fromtimestamp(epoch, tz=ZoneInfo(get_system_timezone())).replace(tzinfo=None)


def poll():
	"""Scheduler, every 5 minutes: keep a reading when logging is on."""
	if not frappe.db.get_single_value("Coffee Settings", "sundryer_log"):
		return
	payload, err = _fetch()
	if payload:
		_record(parse(payload), _settings()[2])
		frappe.db.commit()


def parse(payload, now=None):
	"""Readings in display form, with their age and a stale flag."""
	now = now or time.time()
	rows = []
	for key, item in (payload or {}).items():
		if not isinstance(item, dict):
			continue
		raw, epoch = item.get("value"), flt(item.get("epoch")) or None
		label, group, unit, div = FIELDS.get(key, (key.replace("_", " ").title(), "other", "", None))
		value = raw
		if div:
			try:
				value = round(float(raw) / div, 3)
			except (TypeError, ValueError):
				value = raw
		age = (now - epoch) if epoch else None
		rows.append({"key": key, "label": label, "group": group, "unit": unit, "raw": raw, "value": value,
			"epoch": epoch, "age_s": age, "stale": bool(age is not None and age > STALE_AFTER_S)})
	order = list(FIELDS)
	rows.sort(key=lambda r: (order.index(r["key"]) if r["key"] in order else 99, r["key"]))
	fresh = [r["epoch"] for r in rows if r["epoch"]]
	return {"readings": rows, "last_epoch": max(fresh) if fresh else None}


def _history(name, hours):
	since = time.time() - (cint(hours) or 24) * 3600
	return frappe.get_all("Sun Dryer Reading", filters={"dryer": name, "epoch": [">=", since]},
		fields=["reading_time", "epoch", "air_temperature", "air_humidity", "vpd_kpa", "light_lux", "fan_on"],
		order_by="reading_time asc", limit_page_length=5000)


DAYLIGHT_LUX = 5000  # below this the dryer is not drying (night, heavy cloud)


def _time_over(rows, field, limit, daylight_only=False):
	"""Hours the logged readings spent above a limit (each reading counts until the next, capped)."""
	secs = 0.0
	for i, r in enumerate(rows):
		if r.get(field) is None or flt(r[field]) <= limit:
			continue
		if daylight_only and r.get("light_lux") is not None and flt(r["light_lux"]) < DAYLIGHT_LUX:
			continue
		nxt = rows[i + 1]["reading_time"] if i + 1 < len(rows) else None
		gap = (nxt - r["reading_time"]).total_seconds() if nxt else 300
		secs += min(max(gap, 0), GAP_CAP_S)
	return round(secs / 3600, 2)


@frappe.whitelist()
def get_status(hours=24):
	"""Everything the Sun Dryer page needs: verdict, now, limits, history, sensor health."""
	frappe.only_for(["System Manager", "Coffee Harvest Manager", "Coffee Harvest User", "Stock User"])
	url, token, name = _settings()
	limits = _limits()
	out = {"configured": bool(url), "name": name, "limits": limits, "logging": cint(
		frappe.db.get_single_value("Coffee Settings", "sundryer_log"))}
	if not url:
		return out
	payload, err = _fetch()
	parsed = parse(payload) if payload else {"readings": [], "last_epoch": None}
	if payload:
		try:
			_record(parsed, name)
		except Exception:
			frappe.log_error(title="Sun dryer: could not store a reading")
	rows = parsed["readings"]
	temp, tr = _num(rows, "AIR_TEMPERATURE")
	rh, hr = _num(rows, "AIR_HUMIDITY")
	sent_vpd, vr = _num(rows, "VPD")
	sb, _x = _num(rows, "SHIELD_BATTERY_LEVEL")
	pb, _x = _num(rows, "SPEAR_BATTERY_LEVEL")
	age = (time.time() - tr["epoch"]) if tr and tr["epoch"] else None

	problems, warnings = [], []
	if err:
		problems.append(err)
	if age is None or age > FRESH_S:
		problems.append(_("No fresh reading: the dryer last reported {0}.").format(_ago(age)))
	if temp is not None and temp > limits["max_temp"]:
		problems.append(_("Too hot: {0} °C, the limit is {1} °C. Open vents / shade the dryer.").format(temp, limits["max_temp"]))
	light_now = _num(rows, "LIGHT_INTENSITY")[0]
	if rh is not None and rh > limits["max_humidity"] and (light_now is None or light_now >= DAYLIGHT_LUX):
		problems.append(_("Air too damp: {0} %, the limit is {1} %. The coffee is not drying.").format(rh, limits["max_humidity"]))
	for label, v in ((_("Controller battery"), sb), (_("Probe battery"), pb)):
		if v is not None and v < LOW_BATTERY_V:
			warnings.append(_("{0} low: {1} V.").format(label, v))
	dead = [r for r in rows if r["stale"] and r["group"] in ("climate", "control")]
	if dead:
		warnings.append(_("Not reporting: {0}.").format(", ".join(f"{r['label']} ({_ago(r['age_s'])})" for r in dead)))
	if vr and sent_vpd is not None and temp is not None and rh is not None and abs(sent_vpd - (vpd_kpa(temp, rh) or 0)) > 0.5:
		warnings.append(_("The dryer's own VPD ({0} kPa, {1}) does not match its temperature and humidity; using the calculated {2} kPa.").format(
			sent_vpd, _ago(vr["age_s"]), vpd_kpa(temp, rh)))

	hist = _history(name, hours)
	midnight = _midnight_epoch()
	today = [r for r in hist if flt(r["epoch"]) >= midnight]
	temps = [flt(r["air_temperature"]) for r in today if r["air_temperature"] is not None]
	out.update({
		"status": "bad" if problems else ("warn" if warnings else "ok"),
		"problems": problems, "warnings": warnings,
		"now": {"temp": temp, "humidity": rh, "vpd": vpd_kpa(temp, rh), "light": _num(rows, "LIGHT_INTENSITY")[0],
			"fan": (next((str(r["raw"]) for r in rows if r["key"] == "FAN_POSITION"), None)), "age_s": age,
			"shield_v": sb, "spear_v": pb},
		"today": {"readings": len(today), "expected": int((time.time() - midnight) // 300),
			"hours_too_hot": _time_over(today, "air_temperature", limits["max_temp"]),
			"hours_too_damp": _time_over(today, "air_humidity", limits["max_humidity"], daylight_only=True),
			"max_temp": max(temps) if temps else None, "min_temp": min(temps) if temps else None,
			"avg_temp": round(sum(temps) / len(temps), 1) if temps else None},
		"history": [{"t": r["reading_time"], "e": r["epoch"], "temp": r["air_temperature"], "rh": r["air_humidity"], "vpd": r["vpd_kpa"],
			"light": r["light_lux"], "fan": r["fan_on"]} for r in hist],
		"hours": cint(hours) or 24,
		"sensors": sorted(rows, key=lambda r: (not r["stale"], r["group"] != "climate", r["key"])),
	})
	return out


def _midnight_epoch():
	"""Start of today in the site's timezone, as a unix time."""
	from zoneinfo import ZoneInfo

	from frappe.utils import get_system_timezone

	tz = ZoneInfo(get_system_timezone())
	return datetime.now(tz).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()


def _ago(s):
	if s is None:
		return _("never")
	if s < 90:
		return _("just now")
	if s < 5400:
		return _("{0} min ago").format(int(s // 60))
	if s < 172800:
		return _("{0} h ago").format(round(s / 3600, 1))
	return _("{0} days ago").format(int(s // 86400))
