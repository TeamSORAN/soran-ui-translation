"""Join a finished survey ranking with before/after BAZE usage for the same API key."""
import argparse
from collections import Counter
import csv
from decimal import Decimal
import json
from pathlib import Path
import re
from statistics import mean


def usage_window(directory, suffix=""):
    snapshots = []
    for stage in ("before", "after"):
        content = (directory / f"baze-usage-{stage}{suffix}.json").read_text(encoding="utf-8")
        snapshots.append(json.loads(content, parse_float=Decimal)["usage"])
    before, after = snapshots
    if any(before[key] != after[key] for key in ("start_date", "end_date", "timezone", "group_by", "scope")):
        raise ValueError("Usage snapshots must cover the same period, time zone, grouping and scope")
    if after["group_by"] != "model" or after["scope"] != "key":
        raise ValueError("Expected key-scoped per-model usage")
    return [{r["key"]: r for r in s["rows"]} for s in snapshots]


# USD per million text tokens on 2026-12-04, in uncached input / cached input / output order.
# https://aistudio.google.com/docs/pricing
BATCH_RATES = {"gemini-4-hydrogen": ("0.75", "0.0375", "3.75"),
               "gemini-3.8-flash": ("0.375", "0.0375", "1.875"),
               "gemini-4-neon": ("1.50", "0.075", "7.50")}

BAZE_WINDOW_SUFFIX = {"claude-haiku-5-5": "-haiku", "gpt-6.2-sol": "-sol"}


def batch_results(directory):
    with (directory / "human_means.csv").open(encoding="utf-8-sig", newline="") as stream:
        human = list(csv.DictReader(stream))
    expected = {r["candidate"] for r in human}
    for model, rates in BATCH_RATES.items():
        jobs = sorted((directory / "gemini-batch" / model).glob("job-*.json"))
        tokens = Counter()
        scores = {}
        calls = 0
        complete_usage = True
        for receipt in jobs:
            job = json.loads(receipt.read_text(encoding="utf-8"))
            for key, answer in job.get("answers", {}).items():
                calls += 1
                usage = answer["usage"]
                if "promptTokenCount" not in usage or "totalTokenCount" not in usage:
                    complete_usage = False
                for field in ("promptTokenCount", "cachedContentTokenCount", "candidatesTokenCount", "thoughtsTokenCount"):
                    tokens[field] += usage.get(field, 0)
                if answer["score"] is not None:
                    scores[key] = answer["score"]
        if scores.keys() != expected:
            continue
        inp, cache, out = map(Decimal, rates)
        prompt, cached = tokens["promptTokenCount"], tokens["cachedContentTokenCount"]
        written, thoughts = tokens["candidatesTokenCount"], tokens["thoughtsTokenCount"]
        cost = ((prompt - cached) * inp + cached * cache + (written + thoughts) * out) / 1_000_000
        mae = mean(abs(scores[r["candidate"]] - float(r["human_mean"])) for r in human)
        yield (dict(model="google/" + model, scored=len(scores), mae=mae),
               dict(google_batch_responses=calls, google_input_tokens=prompt, google_cached_tokens=cached,
                    google_answer_tokens=written, google_thinking_tokens=thoughts,
                    google_batch_estimated_usd=cost if complete_usage else ""))


def report(directory):
    original_window = usage_window(directory)
    with (directory / "ranking.csv").open(encoding="utf-8-sig", newline="") as stream:
        ranking = [r for r in csv.DictReader(stream) if not r["model"].startswith("google/")]
    google_usage = {}
    for entry, usage in batch_results(directory):
        ranking.append(entry)
        google_usage[entry["model"]] = usage
    ranking.sort(key=lambda r: Decimal(str(r["mae"])))
    rows = []
    for position, entry in enumerate(ranking, 1):
        name = entry["model"]
        candidate_count = int(entry["scored"])
        filename = re.sub(r"[^\w.-]", "_", name)
        with (directory / f"ratings-{filename}.csv").open(encoding="utf-8-sig", newline="") as stream:
            ids = Counter(r["returned_model"] for r in csv.DictReader(stream))
        if sum(ids.values()) != candidate_count:
            raise ValueError(f"Candidate count differs from ranking for {name}")
        calls, credits = 0, Decimal(0)
        if name.startswith("baze/"):
            model = name.removeprefix("baze/")
            suffix = BAZE_WINDOW_SUFFIX.get(model)
            old, new = usage_window(directory, suffix) if suffix else original_window
            final = new[model]
            initial = old.get(model, {"call_count": 0, "credits": 0})
            calls = final["call_count"] - initial["call_count"]
            credits = Decimal(final["credits"]) - Decimal(initial["credits"])
            if calls < 0 or credits < 0:
                raise ValueError(f"Negative usage delta for {model}")
        missing_ids = ids.pop("", 0)
        rows.append(dict(rank=position, **entry, returned_model_counts=json.dumps(dict(ids), sort_keys=True),
                         returned_model_unrecorded=missing_ids, baze_calls=calls, baze_credits=credits,
                         baze_credits_per_candidate=round(credits / candidate_count, 6),
                         **google_usage.get(name, {})))
    with (directory / "ranking.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=["model", "scored", "mae"])
        writer.writeheader()
        writer.writerows(ranking)
    with (directory / "ranking-with-credits.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=dict.fromkeys(k for r in rows for k in r))
        writer.writeheader()
        writer.writerows(rows)
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    for row in report(args.directory):
        print(row["rank"], row["model"], row["mae"], row["baze_calls"], row["baze_credits"])
