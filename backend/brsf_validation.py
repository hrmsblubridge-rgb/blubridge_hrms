"""BRSF star-value validation — strict per-criterion limits.

Single source of truth for every entry point (manual monthly, manual weekly,
per-instance, parent override) and for flagging historical values that violate
the rules. Values are always WHOLE stars: nothing is silently clamped or
converted, invalid input is rejected with a criterion-specific message.
"""
import math

from fastapi import HTTPException

from brsf_v2 import version_for_month

# code -> (child/entry allowed values, monthly-mode range, parent range mode)
FIXED_INSTANCE_STAR = {"N07": -3, "N08": -4}

# Criteria whose monthly parent value is a single all-or-nothing penalty.
MONTHLY_FIXED = {"N03": (0, -3), "N06": (0, -3), "N09": (0, -1)}
# Ownership (V2 only) — monthly manual 0..4
STATIC_PARENT_RANGE_P07 = (0, 4)

# Static parent ranges (min, max) for criteria that are not instance driven.
STATIC_PARENT_RANGE = {
    "P01": (0, 2), "P02": (0, 5), "P03": (0, 3), "P04": (0, 5), "P05": (0, 5),
}

# Per-child / per-entry allowed values.
CHILD_ALLOWED = {
    "P02": [0, 1], "P04": [0, 1], "P05": [0, 1], "P06": [0, 1],
    "N01": [0, -1], "N02": [0, -2], "N03": [0, -3], "N04": [0, -1],
    "N05": [0, -3], "N06": [0, -3], "N07": [-3], "N08": [-4], "N09": [0, -1],
}

# Star magnitude carried by ONE instance/week/sequence of an instance-driven rule.
PER_INSTANCE_MAGNITUDE = {"P06": 1, "N01": 1, "N02": 2, "N04": 1, "N05": 3,
                          "N07": 3, "N08": 4}

MESSAGES = {
    "P01": "Full Attendance stars must be between 0 and +2.",
    "P02_weekly": "Performance weekly stars can only be 0 or +1.",
    "P02_monthly": "Performance monthly stars must be between 0 and +5.",
    "P03": "Innovation stars must be between 0 and +3 per month.",
    "P04_weekly": "Learning weekly stars can only be 0 or +1.",
    "P04_monthly": "Learning monthly stars must be between 0 and +5.",
    "P05": "Research Attendance weekly stars can only be 0 or +1.",
    "P05_parent": "Research Attendance cannot exceed +5 stars per month.",
    "P06": "Extra Effort allows a maximum of +1 per qualifying worked date.",
    "N01": "Invalid Leave penalty can only be 0 or -1 per leave instance.",
    "N02": "Emergency Leave Violation can only be 0 or -2 per instance.",
    "N03": "Frequent Emergencies can only be 0 or -3 for the selected month.",
    "N04": "Short Research Duration can only be 0 or -1 per week.",
    "N05": "No Proof / Verification can only be 0 or -3 per consecutive leave sequence.",
    "N06": "Frequent Absences can only be 0 or -3 for the selected month.",
    "N09": "Monthly Late Arrivals can only be 0 or -1 for the selected month.",
    "N07": "No Show / Unreachable carries a fixed -3 stars per incident.",
    "N08": "Unsafe Conduct carries a fixed -4 stars per incident.",
    "P07": "Ownership stars must be between 0 and +4 per month.",
}


# --- Star Reward V2 weights (reward months from 2026-10). V1 tables are untouched.
V2_STATIC_PARENT_RANGE = {
    "P01": (0, 6), "P02": (0, 15), "P03": (0, 10), "P04": (0, 20),
    "P05": (0, 10), "P06": (0, 5), "P07": (0, 4),
}
V2_PARENT_ALLOWED = {"P01": [0, 6]}      # V2 Innovation accepts every value 0-10
V2_CHILD_ALLOWED = {"P02": [0, 3], "P04": [0, 4], "P05": [0, 1, 2, 3], "P06": [0, 1]}
V2_MESSAGES = {
    "P01": "Full Attendance stars can only be 0 or +6.",
    "P02_weekly": "Performance weekly stars can only be 0 or +3.",
    "P02_monthly": "Performance monthly stars must be between 0 and +15.",
    "P03": "Innovation stars must be between 0 and +10 per month.",
    "P04_weekly": "Learning weekly stars can only be 0 or +4.",
    "P04_monthly": "Learning monthly stars must be between 0 and +20.",
    "P05": "Weekly Research Engagement stars can only be 0, +1, +2 or +3.",
    "P05_parent": "Payable Research stars must be between 0 and +10.",
    "P06_parent": "Payable Extra Effort stars must be between 0 and +5.",
    "P07": "Ownership stars must be between 0 and +4 per month.",
}


def _is_v2(line: dict) -> bool:
    try:
        return version_for_month(f"{int(line['year']):04d}-{int(line['month']):02d}") == "V2"
    except (KeyError, TypeError, ValueError):
        return False


def _ranges(line: dict) -> dict:
    return {**STATIC_PARENT_RANGE, **(V2_STATIC_PARENT_RANGE if _is_v2(line) else {})}


def _allowed_children(line: dict) -> dict:
    return {**CHILD_ALLOWED, **(V2_CHILD_ALLOWED if _is_v2(line) else {})}


def _msg(line: dict, key: str) -> str:
    if _is_v2(line) and key in V2_MESSAGES:
        return V2_MESSAGES[key]
    return MESSAGES.get(key, "")


def _bad(message: str):
    raise HTTPException(status_code=400, detail=message)


def as_star_int(raw, label="Star value") -> int:
    """Whole-number star parser: rejects blanks, text, NaN/Infinity and decimals."""
    if raw is None or isinstance(raw, bool) or (isinstance(raw, str) and not raw.strip()):
        _bad(f"{label} is required and must be a whole number.")
    try:
        num = float(raw)
    except (TypeError, ValueError):
        _bad(f"{label} must be a whole number.")
    if math.isnan(num) or math.isinf(num):
        _bad(f"{label} must be a whole number.")
    if abs(num - round(num)) > 1e-9:
        _bad(f"{label} must be a whole number — fractional stars are not allowed.")
    return int(round(num))


def _child_count(line: dict) -> int:
    code = line["code"]
    if code in FIXED_INSTANCE_STAR:
        return len(line.get("instances") or [])
    return len(line.get("system_children") or [])


def parent_bounds(line: dict) -> dict:
    """Allowed parent (override / final) values for this line, given its children."""
    code, sign = line["code"], line["sign"]
    if code in MONTHLY_FIXED:
        return {"allowed": list(MONTHLY_FIXED[code]), "min": min(MONTHLY_FIXED[code]), "max": 0}
    if _is_v2(line) and code in V2_PARENT_ALLOWED:
        allowed = V2_PARENT_ALLOWED[code]
        return {"allowed": list(allowed), "min": min(allowed), "max": max(allowed)}
    ranges = _ranges(line)
    if code in ranges:
        lo, hi = ranges[code]
        return {"allowed": None, "min": lo, "max": hi}
    # instance-driven: bounded by number of qualifying children × per-instance star
    step = PER_INSTANCE_MAGNITUDE.get(code, 1)
    span = _child_count(line) * step
    # V2: a fixed per-event penalty can only be applied whole (e.g. -4, -8 — never -3)
    return {"allowed": None, "min": 0 if sign > 0 else -span,
            "max": span if sign > 0 else 0,
            "step": step if (step > 1 and _is_v2(line)) else 1}


def child_limits(line: dict) -> dict:
    """Allowed per-week / per-instance / per-sequence values for this line."""
    code = line["code"]
    return {"allowed": _allowed_children(line).get(code),
            "fixed": FIXED_INSTANCE_STAR.get(code)}


def monthly_entry_range(line: dict) -> dict:
    """Range for the single monthly manual value (P02 / P03 / P04)."""
    lo, hi = _ranges(line).get(line["code"], (0, line.get("cap") or 0))
    return {"min": lo, "max": hi}


def limits_for(line: dict) -> dict:
    """Everything the UI needs to restrict its inputs for this criterion."""
    code = line["code"]
    msg_key = code if code in MESSAGES else None
    return {
        "parent": parent_bounds(line),
        "child": child_limits(line),
        "monthly": monthly_entry_range(line) if line["type"] == "manual" else None,
        "child_count": _child_count(line),
        "message": _msg(line, msg_key or ""),
        "weekly_message": _msg(line, f"{code}_weekly") or _msg(line, code),
        "monthly_message": _msg(line, f"{code}_monthly") or _msg(line, code),
        "version": "V2" if _is_v2(line) else "V1",
    }


def _sign_guard(line: dict, value: int):
    if line["sign"] > 0 and value < 0:
        _bad(f"{line['name']} is a positive criterion — a negative star value is not allowed.")
    if line["sign"] < 0 and value > 0:
        _bad(f"{line['name']} is a negative criterion — a positive star value is not allowed.")


def validate_override(line: dict, raw) -> int:
    """Parent-level override: whole number, correct sign, within criterion limits."""
    value = as_star_int(raw, f"{line['name']} override")
    _sign_guard(line, value)
    b = parent_bounds(line)
    if b["allowed"] is not None:
        if value not in b["allowed"]:
            _bad(_msg(line, line["code"]) or f"Allowed values: {b['allowed']}.")
        return value
    if value < b["min"] or value > b["max"]:
        code = line["code"]
        if code in _ranges(line):
            _bad(_msg(line, f"{code}_parent") or _msg(line, code)
                 or f"Allowed range is {b['min']} to {b['max']}.")
        n = _child_count(line)
        _bad(f"{line['name']} allows {b['min']} to {b['max']} star(s) this month — "
             f"{n} qualifying record(s) × {PER_INSTANCE_MAGNITUDE.get(code, 1)} star.")
    step = b.get("step", 1)
    if step > 1 and value % step:
        _bad(f"{line['name']} carries a fixed {-step} stars per verified record — "
             f"{value} is not a whole multiple.")
    return value


def validate_monthly_entry(line: dict, raw) -> int:
    value = as_star_int(raw, f"{line['name']} monthly stars")
    _sign_guard(line, value)
    r = monthly_entry_range(line)
    if value < r["min"] or value > r["max"]:
        _bad(_msg(line, f"{line['code']}_monthly") or _msg(line, line["code"])
             or f"Allowed range is {r['min']} to {r['max']}.")
    return value


def validate_weekly_entries(line: dict, weekly: list) -> list:
    if not isinstance(weekly, list):
        _bad("Weekly entries must be a list of week values.")
    allowed = _allowed_children(line).get(line["code"]) or [0, 1]
    cleaned, total = [], 0
    for w in weekly:
        if not isinstance(w, dict):
            _bad("Each weekly entry must include a week number and a star value.")
        value = as_star_int(w.get("value", 0), f"{line['name']} week {w.get('week')}")
        if value not in allowed:
            _bad(_msg(line, f"{line['code']}_weekly") or _msg(line, line["code"])
                 or f"Allowed weekly values: {allowed}.")
        total += value
        cleaned.append({"week": w.get("week"), "start": w.get("start"),
                        "end": w.get("end"), "value": value})
    cap = _ranges(line).get(line["code"], (0, line.get("cap") or 0))[1]
    if abs(total) > abs(cap):
        _bad(f"{line['name']} cannot exceed {cap} star(s) per month — "
             f"the weekly entries total {total}.")
    return cleaned


def validate_instance_value(line: dict, raw) -> int:
    """N07 / N08 incidents carry a fixed star value."""
    fixed = FIXED_INSTANCE_STAR.get(line["code"])
    if fixed is None:
        _bad("This criteria does not accept manual instances.")
    if raw is None:
        return fixed
    value = as_star_int(raw, f"{line['name']} incident stars")
    if value != fixed:
        _bad(MESSAGES.get(line["code"], f"A fixed value of {fixed} is required."))
    return value


def validate_child_override(line: dict, raw) -> int:
    """One week / date / leave / sequence may only carry its allowed child values."""
    value = as_star_int(raw, f"{line['name']} record stars")
    _sign_guard(line, value)
    allowed = _allowed_children(line).get(line["code"])
    if allowed and value not in allowed:
        _bad(_msg(line, f"{line['code']}_weekly") or _msg(line, line["code"])
             or f"Allowed values: {allowed}.")
    return value


def line_violation(line: dict):
    """Flag a stored value that breaks the rules — never auto-corrected."""
    code = line["code"]
    problems = []
    b = parent_bounds(line)
    ov = line.get("override_value")
    if ov is not None:
        bad = (ov not in b["allowed"]) if b["allowed"] is not None else (ov < b["min"] or ov > b["max"])
        if not bad and b.get("step", 1) > 1 and int(round(ov)) % b["step"]:
            bad = True
        if bad or abs(ov - round(ov)) > 1e-9:
            problems.append(f"Override {ov:+g} is outside the allowed range for {code}.")
    if line["type"] == "manual" and code not in FIXED_INSTANCE_STAR:
        r = monthly_entry_range(line)
        mv = line.get("manual_value") or 0
        if mv < r["min"] or mv > r["max"] or abs(mv - round(mv)) > 1e-9:
            problems.append(f"Monthly manual value {mv:+g} is outside {r['min']}..{r['max']}.")
        allowed = _allowed_children(line).get(code) or [0, 1]
        for w in line.get("weekly") or []:
            if (w.get("value") or 0) not in allowed:
                problems.append(f"Week {w.get('week')} value {w.get('value'):+g} is not allowed.")
    fixed = FIXED_INSTANCE_STAR.get(code)
    if fixed is not None:
        for i in line.get("instances") or []:
            if i.get("value") != fixed:
                problems.append(f"Incident {i.get('date')} carries {i.get('value'):+g} "
                                f"instead of the fixed {fixed:+g}.")
    fv = line.get("final_value")
    if fv is not None:
        bad = (fv not in b["allowed"]) if b["allowed"] is not None else (fv < b["min"] or fv > b["max"])
        if bad:
            problems.append(f"Final stars {fv:+g} are outside the allowed range "
                            f"({b['min']} to {b['max']}) for {code}.")
    if not problems:
        return None
    return {"invalid": True, "reasons": problems,
            "hint": "Correct this value on the next manual save — historical data is never overwritten automatically."}
