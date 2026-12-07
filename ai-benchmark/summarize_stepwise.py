#!/usr/bin/env python3
"""Per example and step, the passes over the runs of a stepwise ladder series: summarize_stepwise.py <tag> [k]

Since Dec 7 2026 a step passes when the model's last version is right (ok_lastwrite, below): a person steers the model,
or the model tries again, so the errors of the attempts it fixed in the step do not count (Claus). The strict score of
before, no error on the way, is still printed as "with no error on the way".

A step is strictly right (ok) when its files, log and probes are right and it logged no new errors; final state right (ok_final)
leaves the errors out: a model that tests its own app (the HTTP request tool) causes errors on the way to a right
answer, which ok counts against it. Last version right (ok_lastwrite) is in between: the final state is right and no
errors were logged after the model's last accepted write, but for those of exchanges that began before that write (since
Nov 5 2026: they ran on the version before); runs before it was recorded count it as ok."""
import json, os, sys
tag = sys.argv[1]; k = int(sys.argv[2]) if len(sys.argv) > 2 else 1
tags = [f"{tag}-{i}" for i in range(1, k + 1)] if k > 1 else [tag]
steps_dir = os.environ.get("BENCH_STEPS_DIR", "steps-ladder")
names = sorted(os.path.splitext(f)[0] for f in os.listdir(steps_dir) if f.endswith(".json"))
print(f"| example | steps | passes per step ({' '.join(tags)}) | all steps passed | no error on the way | final state right |")
print("|---|---|---|---|---|---|")
total = 0; possible = 0; clean = 0; final = 0; strict = 0
# steps passed with the error count of before Nov 5 2026 (ok_old_slice), in the runs that recorded it
old = 0; old_possible = 0
# and with handled failures counted as errors, the rule before Nov 11 2026 (ok_with_handled)
wh = 0; wh_possible = 0
missing = []


def passed(x):
    """The last version is right; runs before ok_lastwrite was recorded (Nov 5 2026) count ok."""
    return x.get("passed", x.get("ok_lastwrite", x["ok"]))


for n in names:
    per = []; runs = []
    for t in tags:
        p = os.path.join("stepwise", t, n, "results.json")
        if not os.path.exists(p):
            continue
        res = json.load(open(p)); runs.append(res)
    if not runs:
        continue
    steps = max(len(r) for r in runs)
    # a run that recorded fewer steps than the example has: said, so a short run is not read as a short example
    # (r21n-7 recorded 1 of the 3 steps of ai-ticket-classifier, and the round read "9 of 17")
    defined = len(json.load(open(os.path.join(steps_dir, n + ".json"))).get("steps", []))
    for t, r in zip([t for t in tags if os.path.exists(os.path.join("stepwise", t, n, "results.json"))], runs):
        if len(r) < defined:
            missing.append(f"{n} {t}: {len(r)} of {defined} steps recorded")
    steps = max(steps, defined)
    cols = []
    for s in range(steps):
        ok = sum(1 for r in runs if s < len(r) and passed(r[s])); cols.append(f"{ok}/{len(runs)}"); total += ok; possible += len(runs)
    allok = sum(1 for r in runs if r and all(passed(x) for x in r)); clean += allok
    fin = sum(1 for r in runs for x in r if x.get("ok_final", x["ok"])); final += fin
    st = sum(1 for r in runs for x in r if x["ok"]); strict += st
    old += sum(1 for r in runs for x in r if x.get("ok_old_slice"))
    old_possible += sum(1 for r in runs for x in r if "ok_old_slice" in x)
    wh += sum(1 for r in runs for x in r if x.get("ok_with_handled"))
    wh_possible += sum(1 for r in runs for x in r if "ok_with_handled" in x)
    n_steps = sum(len(r) for r in runs)
    print(f"| {n} | {steps} | {' '.join(cols)} | {allok}/{len(runs)} | {st}/{n_steps} | {fin}/{n_steps} |")
print(f"\nsteps passed: {total} of {possible} (the last version right); with no error on the way: {strict} of {possible};"
      f" final state right: {final} of {possible}; runs with every step passed: {clean}")
if old_possible:
    # the error file lists the newest records first, and the count before Nov 5 2026 took the oldest ones
    print(f"with the error count of before Nov 5 2026: {old} of {old_possible} steps passed")
if wh_possible:
    print(f"with handled failures counted as errors (before Nov 11 2026): {wh} of {wh_possible} steps passed")
for m in missing:
    print(f"WARNING: {m}")
