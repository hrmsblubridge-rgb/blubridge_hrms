"""FINAL ACCEPTANCE — calendar detection, normalization tables, money and
recognition rules, checked against the shipped engines. No production data."""
import sys
from calendar import monthrange
from decimal import Decimal

sys.path.insert(0, '/app/backend')

import brsf_v2 as v2                                     # noqa: E402
from brsf_stars import _month_bounds, _week_buckets      # noqa: E402

FAILED = []


def check(name, got, want):
    ok = got == want
    print(f"{'PASS' if ok else 'FAIL'}  {name}: got {got!r} expected {want!r}")
    if not ok:
        FAILED.append(name)


def weeks(month):
    s, e = _month_bounds(month)
    return _week_buckets(s, e)


print("== 3. Automatic calendar-based review weeks ==")
for month in ("2026-10", "2026-11", "2026-12", "2027-01", "2027-02", "2028-02",
              "2026-09", "2026-08"):
    b = weeks(month)
    days = monthrange(int(month[:4]), int(month[5:7]))[1]
    print(f"  {month} ({days} days) → W={v2.available_weeks(b)} :: "
          + " | ".join(f"W{x['week']} {x['start']}→{x['end']} ({len(x['days'])}d)" for x in b))
check("3a October 2026 review weeks", v2.available_weeks(weeks("2026-10")), 5)
check("3b November 2026 review weeks", v2.available_weeks(weeks("2026-11")), 5)
check("3c December 2026 review weeks", v2.available_weeks(weeks("2026-12")), 5)
check("3d January 2027 review weeks", v2.available_weeks(weeks("2027-01")), 5)
check("3e February 2027 review weeks (28 days)", v2.available_weeks(weeks("2027-02")), 4)
check("3f February 2028 review weeks (29 days)", v2.available_weeks(weeks("2028-02")), 5)
check("3g 30-day month September 2026", v2.available_weeks(weeks("2026-09")), 5)
check("3h 31-day month August 2026", v2.available_weeks(weeks("2026-08")), 6)
check("3i only W=4 and W=5 carry V2 formulas", sorted(v2.SUPPORTED_W), [4, 5])
check("3j other configurations are flagged for review",
      [v2.w_needs_review(w) for w in (3, 4, 5, 6)], [True, False, False, True])

print("\n== 3. Normalization tables (FLOOR, per criterion) ==")
check("3k four-week Learning payable (0..4 weeks)",
      [v2.payable_learning(L, 4) for L in range(5)], [0, 5, 10, 15, 20])
check("3l four-week Performance payable (0..4 weeks)",
      [v2.payable_performance(P, 4) for P in range(5)], [0, 3, 7, 11, 15])
check("3m four-week Research payable for raw 0..12",
      [v2.payable_research(R, 4) for R in range(13)],
      [0, 1, 2, 3, 5, 6, 6, 7, 8, 8, 9, 9, 10])
check("3n five-week Learning payable (0..5 weeks)",
      [v2.payable_learning(L, 5) for L in range(6)], [0, 4, 8, 12, 16, 20])
check("3o five-week Performance payable (0..5 weeks)",
      [v2.payable_performance(P, 5) for P in range(6)], [0, 3, 6, 9, 12, 15])
check("3p five-week Research payable for raw 0..15",
      [v2.payable_research(R, 5) for R in range(16)],
      [0, 1, 2, 3, 4, 5, 6, 6, 7, 7, 8, 8, 9, 9, 9, 10])
check("3q every awarded star is a whole number",
      all(isinstance(x, int) for W in (4, 5) for x in
          [v2.payable_learning(i, W) for i in range(W + 1)]
          + [v2.payable_performance(i, W) for i in range(W + 1)]
          + [v2.payable_research(i, W) for i in range(3 * W + 1)]), True)
check("3r research normalization is applied once (R=12, W=4 → N=15 → 10)",
      (v2.normalized_research(12, 4), v2.payable_research(12, 4)), (15, 10))

b4 = v2.score_breakdown(attendance_star=6, L=4, P=4, W=4, R=12, innovation=10, ownership=4,
                        extra_days=0, deduction_total=0)
check("3s W=4 maximum before extra effort is 65", b4["score"], 65)
check("3t W=4 maximum with two extra days is 67",
      v2.score_breakdown(attendance_star=6, L=4, P=4, W=4, R=12, innovation=10, ownership=4,
                         extra_days=2, deduction_total=0)["score"], 67)
check("3u W=4 maximum with five extra days is 70",
      v2.score_breakdown(attendance_star=6, L=4, P=4, W=4, R=12, innovation=10, ownership=4,
                         extra_days=5, deduction_total=0)["score"], 70)
check("3v extra effort beyond five does not raise the payable score",
      v2.score_breakdown(attendance_star=6, L=4, P=4, W=4, R=12, innovation=10, ownership=4,
                         extra_days=7, deduction_total=0)["score"], 70)
check("3w deductions are never normalized (W=4, -7)",
      v2.score_breakdown(attendance_star=6, L=4, P=4, W=4, R=12, innovation=10, ownership=4,
                         extra_days=0, deduction_total=7)["score"], 58)
check("3x a negative final score is preserved",
      v2.score_breakdown(attendance_star=0, L=0, P=0, W=4, R=0, innovation=0, ownership=0,
                         extra_days=0, deduction_total=7)["score"], -7)
check("3y a negative score pays nothing but keeps the actual score",
      (v2.rating_for(-7, 0)["k"], v2.rating_for(-7, 0)["rating"]), (0, 0))

print("\n== 4. Dynamic salary reward cap and payout ==")
for gross, cap in ((35000, 7000), (44000, 8800), (45000, 9000), (55000, 11000),
                   (66000, 13200), (100000, 20000)):
    check(f"4 cap for ₹{gross:,}", v2.cap_for_gross(gross), cap)
check("4g no universal monetary ceiling (₹2,50,000)", v2.cap_for_gross(250000), 50000)
check("4h payout numerators by band",
      [v2.rating_for(s, 2)["k"] for s in (67, 65, 60, 55, 50, 45, 40, 35, 34)],
      [11, 10, 9, 7, 5, 3, 2, 1, 0])
check("4i 67+ without two actual extra days falls back to 10/11",
      (v2.rating_for(67, 1)["k"], v2.rating_for(67, 0)["k"]), (10, 10))
check("4j 67+ with two actual extra days pays 11/11", v2.rating_for(67, 2)["k"], 11)
check("4k ₹66,000 at 67 stars and two extra days → ₹13,200",
      float(v2.reward_amount(13200, 11)), 13200.00)
check("4l ₹66,000 at 65/66 stars → ₹12,000", float(v2.reward_amount(13200, 10)), 12000.00)
split = v2.split_amount(v2.reward_amount(13200, 11))
check("4m 70:30 split of ₹13,200 reconciles exactly",
      (split["learning_share"], split["attendance_share"], split["total"]),
      (9240.0, 3960.0, 13200.0))
split2 = v2.split_amount(v2.reward_amount(13200, 10))
check("4n 70:30 split of ₹12,000 reconciles exactly",
      (split2["learning_share"], split2["attendance_share"], split2["total"]),
      (8400.0, 3600.0, 12000.0))
odd = v2.reward_amount(v2.cap_for_gross(45678), 9)
odd_split = v2.split_amount(odd)
check("4o odd salary keeps two decimals and reconciles",
      (float(odd), round(odd_split["learning_share"] + odd_split["attendance_share"], 2)),
      (float(odd), float(odd)))
check("4p 15 employment days in a 30-day month → ₹6,600 cap",
      v2.cap_for_gross(v2.prorate_gross(66000, 15, 30)), 6600)
check("4q proration precision is kept before the cap",
      v2.prorate_gross(66000, 15, 30), Decimal("33000"))
check("4r leap-February proration (15 of 29 days)",
      v2.cap_for_gross(v2.prorate_gross(66000, 15, 29)), 6827)

print("\n== 7. Recognition rules ==")
weekly_full = [3, 3, 3, 3]
rec_full = v2.recognition(attendance_star=6, research_weekly=weekly_full, extra_days=2,
                          L=4, P=4, innovation=10, R=12, deduction_total=0)
check("7a perfect four-week recognition 32 individual / 30 team (Innovation counts 10)",
      (rec_full["individual_recognition"], rec_full["team_contribution"]), (32, 30))
check("7b Full Attendance adds +6 to both recognition scores",
      [v2.recognition(attendance_star=6, research_weekly=[], extra_days=0, L=0, P=0,
                      innovation=0, R=0, deduction_total=0)[k]
       for k in ("individual_recognition", "team_contribution")], [6, 6])
check("7c Ownership contributes no recognition",
      v2.recognition(attendance_star=0, research_weekly=[], extra_days=0, L=0, P=0,
                     innovation=0, R=0, deduction_total=0)["individual_recognition"], 0)
check("7d seven actual extra days → 5 payable stars",
      v2.score_breakdown(attendance_star=0, L=0, P=0, W=4, R=0, innovation=0, ownership=0,
                         extra_days=7, deduction_total=0)["payable_extra_effort"], 5)
check("7e seven actual extra days → 7 recognition stars",
      v2.recognition(attendance_star=0, research_weekly=[], extra_days=7, L=0, P=0,
                     innovation=0, R=0, deduction_total=0)["individual_recognition"], 7)
check("7f four-week raw research 12 adds 2 recognition stars above the payable 10",
      v2.recognition(attendance_star=0, research_weekly=[], extra_days=0, L=0, P=0,
                     innovation=0, R=12, deduction_total=0)["individual_recognition"], 2)
check("7g normalized learning never fabricates recognition (4 actual weeks → 4)",
      v2.recognition(attendance_star=0, research_weekly=[], extra_days=0, L=4, P=0,
                     innovation=0, R=0, deduction_total=0)["individual_recognition"], 4)
check("7h weekly research of 0 or 1 earns no recognition star",
      v2.recognition(attendance_star=0, research_weekly=[0, 1, 1, 0], extra_days=0, L=0, P=0,
                     innovation=0, R=2, deduction_total=0)["individual_recognition"], 0)
check("7i team average includes eligible zero-score members",
      v2.team_average([26, 26, 22, 14, 0]), 17.6)
check("7j team average of one zero-score member", v2.team_average([0]), 0.0)
check("7k team average of an empty team is undefined", v2.team_average([]), None)

print("\n== 1. Override clamps used by the derived layer ==")
check("1a payable research override clamps to 0..10",
      [v2.score_breakdown(attendance_star=0, L=0, P=0, W=4, R=12, innovation=0, ownership=0,
                          extra_days=0, deduction_total=0,
                          research_payable_override=o)["payable_research"] for o in (0, 7, 10)],
      [0, 7, 10])
check("1b payable extra effort override clamps to 0..5",
      [v2.score_breakdown(attendance_star=0, L=0, P=0, W=4, R=0, innovation=0, ownership=0,
                          extra_days=7, deduction_total=0,
                          extra_payable_override=o)["payable_extra_effort"] for o in (0, 3, 5)],
      [0, 3, 5])

print("\n" + ("ALL PASS" if not FAILED else f"{len(FAILED)} FAILED: {FAILED}"))
sys.exit(1 if FAILED else 0)
