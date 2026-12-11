"""Paired judge-context translation control on the archived interactive-graph-eval-100 run."""

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import csv
from hashlib import sha256
import json
import sqlite3
from statistics import mean

from evaluation import pipeline as p
from evaluation.fresh_translation import source_messages
from evaluation.openai_client import call_openai

DATASET = "interactive-graph-eval-100"
METHOD = "judge_context_only"
METHODS = ("source_only", "html_qa", METHOD, "graph_agent")
RUNS = p.HERE / "runs"
BASE = RUNS / "ui-200-results"
CACHE = RUNS / "eval-100-context-control"
OUT = p.HERE / "results" / DATASET


def records(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def judge_fingerprint(candidate, messages):
    url, _, params = p.JUDGE_SETTINGS
    body = json.dumps({**params, "messages": messages}, sort_keys=True, ensure_ascii=False)
    return sha256("\0".join((candidate, url, body)).encode()).hexdigest()


def translation_prompt(row, mode, judge_text):
    # Copy the rendered evidence including all headings, whitespace and DOM clipping.
    # The blind prompt contains only a synthetic placeholder in the candidate slot.
    start = "\n\n== Fragment of a webpage"
    heading = "Korean" if mode == "before_after" else "korean"
    end = f"\n\n== {heading} Translation of the target string ==\n__CANDIDATE__\n"
    prefix, marker, _ = judge_text.rpartition(end)
    _, first, rest = prefix.partition(start)
    if not marker or not first:
        raise ValueError(f"{row['id']}: unexpected evidence boundaries")
    messages = source_messages(row["source"])
    messages[-1]["content"] += first + rest
    return messages


def prepare():
    baseline = defaultdict(dict)
    for r in records(BASE / "scores.csv"):
        if r["dataset"] != DATASET:
            continue
        group = baseline[r["id"]]
        if r["method"] in group:
            raise ValueError(f"Duplicate baseline: {r['id']}, {r['method']}")
        group[r["method"]] = r
    targets = [r for r in p.load_targets() if r["dataset"] == DATASET]
    if set(baseline) != {r["id"] for r in targets}:
        raise ValueError("Target IDs differ from the archived experiment")
    inputs = {}
    for row in targets:
        key = row["id"]
        group = baseline[key]
        if set(group) != set(p.METHODS):
            raise ValueError(f"{key}: incomplete baseline")
        capture = group["graph_agent"]["capture_source"]
        folder = {"live": "ui-200", "dataset_snapshot": "ui-200-snapshot-supplement"}[capture]
        mode, judge = p.judge_context(RUNS / folder / "eval" / key, row)
        template = judge("__CANDIDATE__")[0]["content"]
        for r in group.values():
            messages = [dict(role="user", content=template.replace("__CANDIDATE__", r["translation"]))]
            if (r["source"] != row["source"] or r["context_mode"] != mode or
                r["capture_source"] != capture or r["requested_judge"] != p.JUDGE or
                judge_fingerprint(r["candidate"], messages) != r["fingerprint"]):
                raise ValueError(f"{key}: reconstructed prompt differs from the scored baseline")
        inputs[key] = (translation_prompt(row, mode, template), template)
    return baseline, inputs


def translate(key, messages, source, cache=CACHE):
    path = cache / f"{key}.json"
    digest = sha256(json.dumps([p.MODEL, p.EFFORT, messages], ensure_ascii=False).encode()).hexdigest()
    if path.exists():
        result = p.read(path)
        if result["prompt_sha256"] != digest:
            raise ValueError(f"{key}: cached translation has a different input")
        return result
    response = call_openai(messages, model=p.MODEL, reasoning_effort=p.EFFORT)
    text = response["text"]
    if text != source and not any("가" <= char <= "힣" for char in text):
        raise ValueError(f"{key}: invalid Korean translation")
    result = dict(id=key, translation=text, prompt_sha256=digest, model=response["model"],
                  response_id=response["response_id"], usage=response["usage"])
    p.save(path, result)
    return result


def score(baseline, inputs, translations, method=METHOD, cache=CACHE):
    pending, new = {}, {}
    for key, result in translations.items():
        previous = baseline[key]
        text = result["translation"]
        candidate = f"{DATASET}/{key}/" + sha256(text.encode()).hexdigest()
        matched = next((r for r in previous.values() if r["translation"] == text), None)
        r = {**previous["source_only"], "method": method, "candidate": candidate, "translation": text}
        if matched:
            r.update({k: matched[k] for k in ("score", "returned_judge", "fingerprint")})
        else:
            pending[candidate] = [dict(role="user", content=inputs[key][1].replace("__CANDIDATE__", text))]
        new[key] = r
    print(f"Judge: {len(pending)} distinct new candidates, {len(new)-len(pending)} shared scores", flush=True)
    with closing(sqlite3.connect(cache / "ratings.sqlite")) as db:
        p.init_ratings(db)
        ratings = p.score_candidates(db, "baze/" + p.JUDGE, p.JUDGE_SETTINGS, pending,
                                     workers=4, interval=0.55, per_candidate_cache=True)
    for key, r in new.items():
        if r["candidate"] in pending:
            value, model, _, fingerprint = ratings[r["candidate"]]
            r.update(score=value, returned_judge=model, fingerprint=fingerprint)
        baseline[key][method] = r


def report(baseline, translations):
    totals = {r["method"]: int(r["total_tokens"]) for r in records(BASE / "tokens-by-method.csv")
              if r["dataset"] == DATASET}
    totals[METHOD] = sum(r["usage"]["total_tokens"] for r in translations.values())
    scores, summary = [], []
    for method in METHODS:
        group = [r[method] for r in baseline.values()]
        values = [int(r["score"]) for r in group]
        if len(values) != 100 or not all(1 <= s <= 5 for s in values):
            raise ValueError("Incomplete or invalid scores")
        counts = Counter(values)
        summary.append(dict(method=method, n=len(values), mean=mean(values),
                            **{f"score_{n}": counts[n] for n in range(1, 6)},
                            tokens_per_item=totals[method] / len(values)))
        scores.extend(group)
    OUT.mkdir(parents=True, exist_ok=True)
    p.write_csv(OUT / "scores.csv", scores[0].keys(), sorted(scores, key=lambda r: (r["id"], METHODS.index(r["method"]))))
    p.write_csv(OUT / "summary.csv", summary[0].keys(), summary)
    print((OUT / "summary.csv").read_text(encoding="utf-8-sig"), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Verify all 300 archived scoring prompts offline")
    args = parser.parse_args()
    baseline, inputs = prepare()
    print("Verified 100 captures and 300 archived judge fingerprints.", flush=True)
    if args.check:
        return
    CACHE.mkdir(parents=True, exist_ok=True)

    def run(key):
        return translate(key, inputs[key][0], baseline[key]["source_only"]["source"])

    keys = list(inputs)
    # Verify provider access before scheduling the remaining requests.
    translations = {keys[0]: run(keys[0])}
    with ThreadPoolExecutor(max_workers=6) as pool:
        for key, result in zip(keys[1:], pool.map(run, keys[1:])):
            translations[key] = result
            if len(translations) % 10 == 0:
                print(f"Translated {len(translations)}/100", flush=True)
    score(baseline, inputs, translations)
    report(baseline, translations)


if __name__ == "__main__":
    main()
