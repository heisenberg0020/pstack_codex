"""Measure complete, isolated CLI invocations under a frozen operator budget."""
from math import isfinite
from statistics import median
from time import perf_counter_ns

from benny_project import run


def validate(policy):
    limits = {"min_baseline_ms", "max_after_ms", "min_speedup", "max_control_ratio"}
    if (not isinstance(policy, dict) or set(policy) != limits | {"samples"}
            or type(policy["samples"]) is not int or policy["samples"] not in (3, 5, 7, 9)
            or any(type(policy[key]) not in (float, int) or not 0 < policy[key] <= 10000
                   or not isfinite(policy[key]) for key in limits)
            or policy["min_speedup"] <= 1 or policy["max_control_ratio"] < 1):
        raise ValueError("Expected an odd sample count and bounded positive CLI performance thresholds")


def sample(project, plan, *versions):
    """Alternate the order of the two builds, timing app runs but not the separate suite."""
    driver = project.get("driver", "python")
    results = [{"stable": True, "timing": {"symptom_ms": [], "control_ms": []}} for _ in versions]
    order = list(zip(versions, results))
    for _ in range(project["performance"]["samples"]):
        for label, field in (("symptom", "stdin"), ("control", "control_stdin")):
            for files, result in order:
                start = perf_counter_ns()
                observed = run(files, [project["entry"]], plan[field], driver)
                elapsed_ms = (perf_counter_ns() - start) / 1_000_000
                result["timing"][label + "_ms"].append(elapsed_ms)
                if observed != result.setdefault(label, observed):
                    result["stable"] = False
        order.reverse()
    for files, result in zip(versions, results):
        timing = result["timing"]
        for label in ("symptom", "control"):
            timing[label + "_median_ms"] = median(timing[label + "_ms"])
        result["suite"] = run(files, project["tests"], "", driver)
    return results


def baseline(folder, project, plan, files, target, replay):
    from benny_case import read, save
    path = folder / "before.json"
    if path.exists():
        before = read(path)
    elif replay:
        raise RuntimeError("Missing original performance baseline")
    else:
        before, = sample(project, plan, files)
        save(path, before)
    if (not before["stable"] or before["symptom"] != target or before["control"]["exit"]
            or before["suite"]["exit"] or "Ran 0 tests in " in before["suite"]["stderr"]):
        return before, "baseline_failed"
    if before["timing"]["symptom_median_ms"] < project["performance"]["min_baseline_ms"]:
        return before, "not_reproduced"
    return before, None


def equivalent(left, right):
    from benny_case import comparable_suite
    return (left["stable"] and right["stable"] and left["symptom"] == right["symptom"]
            and left["control"] == right["control"]
            and comparable_suite(left["suite"]) == comparable_suite(right["suite"]))


def evaluate(before, after, policy):
    """Return the failing gate, or None. Always check correctness before speed."""
    if not equivalent(before, after):
        return "regression"
    original, candidate = after["paired_baseline"], after["timing"]
    slow = original["symptom_median_ms"]
    fast = candidate["symptom_median_ms"]
    if slow < policy["min_baseline_ms"]:
        return "not_reproduced"
    if candidate["control_median_ms"] > original["control_median_ms"] * policy["max_control_ratio"]:
        return "regression"
    if fast > policy["max_after_ms"] or fast * policy["min_speedup"] > slow:
        return "fix_failed"
    return None


def compare(folder, project, plan, files, fixed, before, replay):
    from benny_case import read, save
    path = folder / "after.json"
    if replay and not path.exists():
        raise RuntimeError("Missing original performance comparison")
    original, fresh = sample(project, plan, files, fixed)
    if not equivalent(original, before):
        raise RuntimeError("Original CLI output or tests changed during paired measurements")
    fresh["paired_baseline"] = original["timing"]
    policy = project["performance"]
    if not path.exists():
        save(path, fresh)
        return fresh, evaluate(before, fresh, policy)
    # The frozen review packet contains the first measurements. Fresh trials
    # must independently pass the same gates without matching the original clock.
    saved = read(path)
    return saved, evaluate(before, fresh, policy) or evaluate(before, saved, policy)
