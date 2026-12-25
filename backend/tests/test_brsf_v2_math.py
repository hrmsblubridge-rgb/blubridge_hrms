"""Star Reward V2 — every lookup value and monetary example from the approved brief."""
import sys
sys.path.insert(0, '/app/backend')
from decimal import Decimal  # noqa: E402

from brsf_v2 import (  # noqa: E402
    payable_learning, payable_performance, normalized_research, payable_research,
    research_payable_from_normalized, research_tier, rating_for, cap_for_gross,
    reward_amount, split_amount, prorate_gross, score_breakdown, recognition,
    team_average, version_for_month,
)

fails = []


def eq(name, got, want):
    ok = got == want
    print(f"{'PASS' if ok else 'FAIL'}  {name}: {got}" + ("" if ok else f" (expected {want})"))
    if not ok:
        fails.append(name)


# ---- version resolution
eq("version 2026-02", version_for_month("2026-02"), "V1")
eq("version 2026-09", version_for_month("2026-09"), "V1")
eq("version 2026-10", version_for_month("2026-10"), "V2")
eq("version 2027-03", version_for_month("2027-03"), "V2")

# ---- required lookup tables
eq("W=4 learning", [payable_learning(l, 4) for l in range(5)], [0, 5, 10, 15, 20])
eq("W=4 performance", [payable_performance(p, 4) for p in range(5)], [0, 3, 7, 11, 15])
eq("W=4 normalized research", [normalized_research(r, 4) for r in range(13)],
   [0, 1, 2, 3, 5, 6, 7, 8, 10, 11, 12, 13, 15])
eq("W=4 payable research", [payable_research(r, 4) for r in range(13)],
   [0, 1, 2, 3, 5, 6, 6, 7, 8, 8, 9, 9, 10])
eq("W=5 learning", [payable_learning(l, 5) for l in range(6)], [0, 4, 8, 12, 16, 20])
eq("W=5 performance", [payable_performance(p, 5) for p in range(6)], [0, 3, 6, 9, 12, 15])
eq("W=5 payable research", [payable_research(r, 5) for r in range(16)],
   [0, 1, 2, 3, 4, 5, 6, 6, 7, 7, 8, 8, 9, 9, 9, 10])
eq("N conversion 0..15", [research_payable_from_normalized(n) for n in range(16)],
   [0, 1, 2, 3, 4, 5, 6, 6, 7, 7, 8, 8, 9, 9, 9, 10])

# ---- research tier boundaries (minutes)
eq("tiers 9:29/9:30/9:59/10:00/10:29/10:30/10:59/11:00",
   [research_tier(m) for m in (569, 570, 599, 600, 629, 630, 659, 660)],
   [0, 0, 0, 1, 1, 2, 2, 3])
eq("tier for missing data", research_tier(None), 0)

# ---- W=4, L=3, P=2, R=8 -> 15, 7, 8
eq("W=4 L=3", payable_learning(3, 4), 15)
eq("W=4 P=2", payable_performance(2, 4), 7)
eq("W=4 R=8", payable_research(8, 4), 8)

# ---- W=4 perfect month, E=2
b = score_breakdown(attendance_star=6, L=4, P=4, W=4, R=12, innovation=10, ownership=4,
                    extra_days=2, deduction_total=0)
eq("W=4 perfect R/N/research", (b["R"], b["N"], b["payable_research"]), (12, 15, 10))
eq("W=4 perfect learning/performance", (b["payable_learning"], b["payable_performance"]), (20, 15))
eq("W=4 perfect groups", (b["attendance_group"], b["learning_group"]), (18, 49))
eq("W=4 perfect score", b["score"], 67)
rec = recognition(attendance_star=6, research_weekly=[3, 3, 3, 3], extra_days=2, L=4, P=4,
                  innovation=10, R=12, deduction_total=0)
eq("W=4 perfect recognition (Innovation counts 10)",
   (rec["individual_recognition"], rec["team_contribution"]), (32, 30))
cap = cap_for_gross(66000)
eq("cap 66,000", cap, 13200)
r = rating_for(b["score"], 2)
eq("rating at 67 with E=2", (r["rating"], r["k"]), (7, 11))
amt = reward_amount(cap, r["k"])
eq("reward 66,000 k=11", float(amt), 13200.0)
eq("split 13,200", split_amount(amt), {"learning_share": 9240.0, "attendance_share": 3960.0,
                                       "total": 13200.0})

# ---- E sweep 0..5 at W=4 perfect
scores, payouts = [], []
for e in range(6):
    bb = score_breakdown(attendance_star=6, L=4, P=4, W=4, R=12, innovation=10, ownership=4,
                         extra_days=e, deduction_total=0)
    rr = rating_for(bb["score"], e)
    scores.append(bb["score"])
    payouts.append(float(reward_amount(cap_for_gross(66000), rr["k"])))
eq("E sweep scores", scores, [65, 66, 67, 68, 69, 70])
eq("E sweep payouts", payouts, [12000.0, 12000.0, 13200.0, 13200.0, 13200.0, 13200.0])
rov = rating_for(70, 1)
eq("S>=67 with E<2 pays at most 12,000",
   (rov["k"], float(reward_amount(13200, rov["k"]))), (10, 12000.0))
eq("fallback reason present", bool(rov["fallback_reason"]), True)

# ---- W=5 perfect at 11h, E=2
b5 = score_breakdown(attendance_star=6, L=5, P=5, W=5, R=15, innovation=10, ownership=4,
                     extra_days=2, deduction_total=0)
eq("W=5 11h score", (b5["R"], b5["payable_research"], b5["score"]), (15, 10, 67))
rec5 = recognition(attendance_star=6, research_weekly=[3] * 5, extra_days=2, L=5, P=5,
                   innovation=10, R=15, deduction_total=0)
eq("W=5 11h recognition", (rec5["individual_recognition"], rec5["team_contribution"]), (38, 33))
eq("W=5 11h payout at 55,000",
   float(reward_amount(cap_for_gross(55000), rating_for(67, 2)["k"])), 11000.0)

# ---- W=5 at 10.5h, E=2
b5b = score_breakdown(attendance_star=6, L=5, P=5, W=5, R=10, innovation=10, ownership=4,
                      extra_days=2, deduction_total=0)
eq("W=5 10.5h score", (b5b["R"], b5b["payable_research"], b5b["score"]), (10, 8, 65))
rec5b = recognition(attendance_star=6, research_weekly=[2] * 5, extra_days=2, L=5, P=5,
                    innovation=10, R=10, deduction_total=0)
eq("W=5 10.5h recognition", (rec5b["individual_recognition"], rec5b["team_contribution"]), (33, 33))
eq("W=5 10.5h payout at 45,000",
   float(reward_amount(cap_for_gross(45000), rating_for(65, 2)["k"])), 8181.82)

# ---- recognition examples with E=5 / E=7
eq("W=5 E=5 recognition", (lambda r: (r["individual_recognition"], r["team_contribution"]))(
    recognition(attendance_star=6, research_weekly=[3] * 5, extra_days=5, L=5, P=5,
                innovation=10, R=15, deduction_total=0)), (41, 36))
eq("W=4 E=5 recognition", (lambda r: (r["individual_recognition"], r["team_contribution"]))(
    recognition(attendance_star=6, research_weekly=[3] * 4, extra_days=5, L=4, P=4,
                innovation=10, R=12, deduction_total=0)), (35, 33))
eq("W=5 E=7 recognition", (lambda r: (r["individual_recognition"], r["team_contribution"]))(
    recognition(attendance_star=6, research_weekly=[3] * 5, extra_days=7, L=5, P=5,
                innovation=10, R=15, deduction_total=0)), (43, 38))
eq("payable-only research override earns no extra recognition",
   recognition(attendance_star=6, research_weekly=[3, 3, 3, 1], extra_days=2, L=4, P=4,
               innovation=10, R=10, deduction_total=0)["individual_recognition"],
   recognition(attendance_star=6, research_weekly=[3, 3, 3, 1], extra_days=2, L=4, P=4,
               innovation=10, R=10, deduction_total=0)["team_contribution"])

# ---- every rating boundary and k
ks = [rating_for(s, 5)["k"] for s in (70, 67, 66, 65, 64, 60, 59, 55, 54, 50, 49, 45, 44, 40, 39, 35, 34, 0)]
eq("rating boundaries k", ks, [11, 11, 10, 10, 9, 9, 7, 7, 5, 5, 3, 3, 2, 2, 1, 1, 0, 0])
for gross, expected in ((66000, [13200, 12000, 10800, 8400, 6000, 3600, 2400, 1200, 0]),
                        (55000, [11000, 10000, 9000, 7000, 5000, 3000, 2000, 1000, 0]),
                        (45000, [9000, 8181.82, 7363.64, 5727.27, 4090.91, 2454.55, 1636.36, 818.18, 0])):
    got = [float(reward_amount(cap_for_gross(gross), k)) for k in (11, 10, 9, 7, 5, 3, 2, 1, 0)]
    eq(f"payout ladder {gross}", got, [float(x) for x in expected])

# ---- caps and proration
eq("cap 45,678", cap_for_gross(45678), 9135)
eq("cap 100,000", cap_for_gross(100000), 20000)
eq("ordinary LOP never reduces the cap basis", cap_for_gross(66000), 13200)
eq("joining/exit 15 of 30 days", cap_for_gross(prorate_gross(66000, 15, 30)), 6600)
eq("leap-February proration 29/29", cap_for_gross(prorate_gross(66000, 29, 29)), 13200)
eq("leap-February proration 15/29", cap_for_gross(prorate_gross(66000, 15, 29)), 6827)

# ---- negative score
neg = rating_for(-4, 3)
eq("negative score keeps actual score and pays nothing", (neg["rating"], neg["k"]), (0, 0))

# ---- deductions applied once
eq("four lates produce -4 total for the two rules",
   score_breakdown(attendance_star=0, L=0, P=0, W=4, R=0, innovation=0, ownership=0,
                   extra_days=0, deduction_total=4)["score"], -4)

# ---- team averages
eq("team average [26,26,22,14,0]", team_average([26, 26, 22, 14, 0]), 17.6)
eq("team average with negatives", team_average([10, -4]), 3.0)
eq("empty team", team_average([]), None)

print()
print(f"{'ALL PASS' if not fails else 'FAILURES: ' + ', '.join(fails)}")
sys.exit(1 if fails else 0)
