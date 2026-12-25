"""BRSF Star Reward V2 — version resolution, integer normalization, scoring,
variable pay and recognition.

V1 (as implemented) applies to reward months up to and including 2026-09.
V2 applies from 2026-10 until the next approved effective month. The applied
version is persisted with every generated V2 result and a finalized month is
never re-versioned.

Everything here is additive: V2 reuses the V1 criteria engine (`brsf_stars`),
its eligibility, week boundaries, attendance/research/leave sources, manual
entries, System Value / override / delete layers, audit and finalization.
Only the weights, the normalization and the pay/recognition layer are new.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional

V1_LAST_MONTH = "2026-09"
V2_FIRST_MONTH = "2026-10"

# --------------------------------------------------------------- version
def version_for_month(month: str) -> str:
    """Reward-month → applied framework version (Asia/Kolkata month selection)."""
    return "V2" if str(month)[:7] >= V2_FIRST_MONTH else "V1"


def is_v2(month: str) -> bool:
    return version_for_month(month) == "V2"


# --------------------------------------------------------- V2 star weights
ATTENDANCE_STARS = 6            # P01, all-or-nothing
LEARNING_WEEK_STARS = 4         # P04 per qualifying week
PERFORMANCE_WEEK_STARS = 3      # P02 per qualifying week
INNOVATION_STARS = 10           # P03 monthly
OWNERSHIP_MAX = 4               # P07 monthly 0..4 (V2 only)
EXTRA_EFFORT_CAP = 5            # P06 payable cap (recognition is uncapped)
LEARNING_PAYABLE_MAX = 20
PERFORMANCE_PAYABLE_MAX = 15
RESEARCH_NORMALIZED_MAX = 15
ATTENDANCE_GROUP_MAX = 21
LEARNING_GROUP_MAX = 49

# Weekly research engagement tiers (minutes of average active research/day)
RESEARCH_TIERS = ((660, 3), (630, 2), (600, 1))   # >=11h, >=10h30, >=10h
RESEARCH_SHORTFALL_MINUTES = 570                  # below 9h30 → -1 for that week


def research_tier(avg_minutes: Optional[float]) -> int:
    """Highest single tier only. None (no valid day) → 0 and must be flagged."""
    if avg_minutes is None:
        return 0
    for threshold, stars in RESEARCH_TIERS:
        if avg_minutes >= threshold:
            return stars
    return 0


# ------------------------------------------------------ integer normalization
def _floor_div(numerator: int, denominator: int) -> int:
    """Integer division — never rounds up, never pools remainders."""
    if denominator <= 0:
        raise ValueError("W must be a positive number of review weeks")
    return numerator // denominator


def payable_learning(L: int, W: int) -> int:
    return min(_floor_div(LEARNING_PAYABLE_MAX * int(L), int(W)), LEARNING_PAYABLE_MAX)


def payable_performance(P: int, W: int) -> int:
    return min(_floor_div(PERFORMANCE_PAYABLE_MAX * int(P), int(W)), PERFORMANCE_PAYABLE_MAX)


def normalized_research(R: int, W: int) -> int:
    """N = FLOOR(5R/W), capped at 15. Never applied twice."""
    return min(_floor_div(5 * int(R), int(W)), RESEARCH_NORMALIZED_MAX)


def research_payable_from_normalized(N: int) -> int:
    """Single conversion of N → payable research stars (0..10)."""
    n = int(N)
    if n <= 5:
        return max(n, 0)
    if n <= 7:
        return 6
    if n <= 9:
        return 7
    if n <= 11:
        return 8
    if n <= 14:
        return 9
    return 10


def payable_research(R: int, W: int) -> int:
    return research_payable_from_normalized(normalized_research(R, W))


def payable_from_raw(raw: int, W: int, maximum: int) -> int:
    """Monthly raw stars → payable stars: MIN(max, FLOOR(raw × 5 / W)).

    Used for an authorized monthly aggregate (Excel) where the raw total is not
    a whole number of per-week achievements.
    """
    return min(_floor_div(5 * int(raw), int(W)), int(maximum))


# --------------------------------------------------------------- rating
# (minimum score, rating, level, payout numerator k over 11)
RATING_TABLE = [
    (67, 7, "Research Premier", 11),
    (65, 6, "Research Champion – Advanced", 10),
    (60, 6, "Research Champion", 9),
    (55, 5, "Research Outstanding", 7),
    (50, 4, "Research Excellence", 5),
    (45, 3, "Research Elite", 3),
    (40, 2, "Research Consistent", 2),
    (35, 1, "Satisfactory", 1),
    (0, 0, "Development", 0),
]
PAYOUT_DENOMINATOR = 11
FULL_PAYOUT_MIN_SCORE = 67
FULL_PAYOUT_MIN_EXTRA_DAYS = 2


def rating_for(score: int, extra_days: int) -> dict:
    """Rating / level / payout rate. Full payout always needs S>=67 AND E>=2
    actual distinct qualifying worked dates — never an override alone."""
    s, e = int(score), int(extra_days)
    if s < 0:
        return {"rating": 0, "level": "Disciplinary Review", "k": 0, "payout_percent": 0.0,
                "fallback_reason": "Negative final score — disciplinary review required",
                "review": "disciplinary"}
    fallback = None
    if s >= FULL_PAYOUT_MIN_SCORE and e < FULL_PAYOUT_MIN_EXTRA_DAYS:
        rating, level, k = 6, "Research Champion – Advanced", 10
        fallback = (f"Score {s} qualifies for full payout, but only {e} verified extra-effort "
                    f"date(s) — {FULL_PAYOUT_MIN_EXTRA_DAYS} are required")
    else:
        for minimum, rating, level, k in RATING_TABLE:
            if s >= minimum:
                break
    review = None
    if 1 <= rating <= 9 and s < FULL_PAYOUT_MIN_SCORE:
        review = "counselling"
    if rating == 0:
        review = "disciplinary"
    return {"rating": rating, "level": level, "k": k,
            "payout_percent": float(round(Decimal(k * 100) / Decimal(PAYOUT_DENOMINATOR), 2)),
            "fallback_reason": fallback, "review": review}


# --------------------------------------------------------------- money
def money(value) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def cap_for_gross(eligible_gross) -> int:
    """20% of the applicable eligible gross, FLOOR to whole rupees."""
    return int((Decimal(str(eligible_gross)) * Decimal("0.20")).to_integral_value(rounding="ROUND_FLOOR"))


def reward_amount(cap: int, k: int) -> Decimal:
    """cap * k / 11 — exact fraction, rounded once to two decimals."""
    if not k:
        return Decimal("0.00")
    return money(Decimal(cap) * Decimal(k) / Decimal(PAYOUT_DENOMINATOR))


def split_amount(amount: Decimal) -> dict:
    """70% Learning / 30% Attendance with paise reconciled exactly."""
    learning = money(Decimal(amount) * Decimal("0.70"))
    attendance = money(Decimal(amount) - learning)
    return {"learning_share": float(learning), "attendance_share": float(attendance),
            "total": float(money(learning + attendance))}


def prorate_gross(gross, eligible_days: int, days_in_month: int) -> Decimal:
    """Only for otherwise-eligible partial joining/exit months. Precision kept."""
    if not days_in_month:
        raise ValueError("days_in_month must be positive")
    return Decimal(str(gross)) * Decimal(int(eligible_days)) / Decimal(int(days_in_month))


# --------------------------------------------------------------- scoring
def score_breakdown(*, attendance_star: int, L: int, P: int, W: int, R: int,
                    innovation: int, ownership: int, extra_days: int,
                    deduction_total: int, research_payable_override: Optional[int] = None,
                    extra_payable_override: Optional[int] = None,
                    learning_payable_override: Optional[int] = None,
                    performance_payable_override: Optional[int] = None) -> dict:
    """Every value is a whole star. Deductions are applied once, as magnitudes."""
    n = normalized_research(R, W)
    research_pay = (int(research_payable_override) if research_payable_override is not None
                    else research_payable_from_normalized(n))
    extra_pay = (int(extra_payable_override) if extra_payable_override is not None
                 else min(int(extra_days), EXTRA_EFFORT_CAP))
    learn_pay = (int(learning_payable_override) if learning_payable_override is not None
                 else payable_learning(L, W))
    perf_pay = (int(performance_payable_override) if performance_payable_override is not None
                else payable_performance(P, W))

    attendance_group = min(int(attendance_star) + research_pay + extra_pay, ATTENDANCE_GROUP_MAX)
    learning_group = min(learn_pay + perf_pay + int(innovation) + int(ownership), LEARNING_GROUP_MAX)
    score = attendance_group + learning_group - abs(int(deduction_total))
    return {
        "W": int(W), "L": int(L), "P": int(P), "R": int(R), "N": n,
        "attendance_star": int(attendance_star),
        "payable_learning": learn_pay, "payable_performance": perf_pay,
        "payable_research": research_pay, "payable_extra_effort": extra_pay,
        "innovation": int(innovation), "ownership": int(ownership),
        "extra_days": int(extra_days),
        "attendance_group": attendance_group, "learning_group": learning_group,
        "deduction_total": -abs(int(deduction_total)),
        "score": int(score),
    }


def recognition(*, attendance_star: int, research_weekly: list, extra_days: int,
                L: int, P: int, innovation: int, R: int, deduction_total: int) -> dict:
    """Recognition uses ACTUAL verified achievements — never normalized values.
    Weekly research of 0 or 1 earns no recognition star."""
    research_weeks = sum(1 for v in research_weekly if int(v or 0) >= 2)
    common = (ATTENDANCE_STARS if int(attendance_star) > 0 else 0)
    common += research_weeks + int(extra_days) + int(L) + int(P)
    common += int(innovation)      # V2 Innovation counts one-for-one (0-10)
    common -= abs(int(deduction_total))
    individual = common + max(0, int(R) - 10)
    return {"team_contribution": int(common), "individual_recognition": int(individual),
            "recognition_research_weeks": research_weeks}


def team_average(contributions: list) -> Optional[float]:
    """Exact average over ALL eligible confirmed members, including zero and
    negative contributions. None when the team has no eligible member."""
    if not contributions:
        return None
    total = sum(int(c) for c in contributions)
    return float(round(Decimal(total) / Decimal(len(contributions)), 2))


# ------------------------------------------------------- calendar weeks (W)
def available_weeks(week_buckets: list) -> int:
    """W = number of available calendar review weeks derived from the existing V1
    week boundaries. Partial weeks with applicable working days count; weeks with
    no working day are genuinely unavailable. Never reduced for an individual's
    leave, LOP, missing records or failed achievements."""
    return sum(1 for b in week_buckets if b.get("days"))


SUPPORTED_W = (4, 5)


def w_needs_review(W: int) -> bool:
    return int(W) not in SUPPORTED_W
