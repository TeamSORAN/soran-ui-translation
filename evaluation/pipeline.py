"""Fresh 200-item experiment. From the repository root: python -m evaluation.pipeline plan"""

import argparse
import csv
from contextlib import closing, contextmanager
from functools import partial
from hashlib import sha256
import json
from pathlib import Path
import random
import re
import sqlite3
from statistics import mean
import sys
from urllib.parse import urlsplit

from evaluation.fresh_translation import (
    EFFORT, METHODS, MODEL, REPO_ROOT, judge_context, read, save, translate_item,
)
from evaluation.openai_client import resolve_openai_api_key
from evaluation.openai_batch import BatchQueue, MAX_REQUESTS
from models import safe_error

sys.path.insert(0, str(REPO_ROOT / "experiments"))
from select_translation_judge import init_ratings, score_candidates, write_csv

HERE = Path(__file__).resolve().parent
DATASETS = {"interactive-graph-eval-100": "eval", "interactive-graph-ui-100-20261203": "ui"}
TARGET_FIELDS = {"id", "site", "domain", "category", "url", "source", "role"}
JUDGE = "qwen3.8-flash"
JUDGE_SETTINGS = ("https://factchat-cloud.mindlogic.ai/v1/gateway/chat/completions/",
                  "BAZE_API_KEY", {"model": JUDGE})


def load_targets():
    rows = []
    for dataset in DATASETS:
        path = HERE / "datasets" / dataset / "targets.jsonl"
        items = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        if len(items) != 100 or len({r["id"] for r in items}) != 100:
            raise ValueError(f"{dataset}: expected 100 unique target IDs")
        for r in items:
            if (set(r) != TARGET_FIELDS or not all(isinstance(v, str) and v.strip() for v in r.values())
                    or not re.fullmatch(r"[a-zA-Z0-9_-]+", r["id"])
                    or urlsplit(r["url"]).scheme not in ("https", "http") or not urlsplit(r["url"]).hostname):
                raise ValueError(f"{path}: invalid target descriptor {r.get('id')}")
            rows.append(dict(dataset=dataset, **r))
    return rows


def protocol(rows):
    # A resumed run must use the same targets, prompts, browser collector and models.
    inputs = (
        "evaluation/pipeline.py", "evaluation/fresh_translation.py", "evaluation/openai_client.py",
        "evaluation/openai_batch.py", "evaluation/dom_context.py", "graph_agent/build.py", "graph_agent/models.py",
        "graph_agent/common.py", "graph_agent/explore.py", "graph_agent/screen.js",
        "graph_agent/translation_html.py", "graph_agent/vendor/joe_shin/process_html.py",
        "contextless-web-translation/run.py", "contextless-web-translation/process_html.py",
        "experiments/select_translation_judge.py",
    )
    def digest(value):
        return sha256(value.encode("utf-8")).hexdigest()
    return dict(targets_sha256=digest(json.dumps(rows, ensure_ascii=False, sort_keys=True)),
                code_sha256={p: digest((REPO_ROOT / p).read_text(encoding="utf-8")) for p in inputs},
                translator=MODEL, reasoning_effort=EFFORT, transport="openai_batch",
                judge=JUDGE, methods=list(METHODS))


@contextmanager
def open_run(folder, rows, create):
    manifest = folder / "protocol.json"
    expected = protocol(rows)
    if not manifest.exists() and (not create or (folder.exists() and any(folder.iterdir()))):
        raise ValueError("Use an empty run directory for a new collection, or a matching existing run.")
    folder.mkdir(parents=True, exist_ok=True)
    # OS releases this exclusive writer lock on interruption, including on Windows.
    with closing(sqlite3.connect(folder / "run-lock.sqlite", timeout=0)) as lock:
        lock.execute("BEGIN IMMEDIATE")
        if manifest.exists():
            if read(manifest) != expected:
                raise ValueError("Targets or pipeline changed. Choose a new --run-dir.")
        else:
            save(manifest, expected)
        yield


def item_dir(folder, row):
    return folder / DATASETS[row["dataset"]] / row["id"]


def translate(folder, rows, batch_size):
    from openai import OpenAI
    key, _ = resolve_openai_api_key()
    if any(not (item_dir(folder, row) / "capture").is_dir() for row in rows):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as browser:
            browser.chromium.launch().close()
    with (OpenAI(api_key=key, base_url="https://api.openai.com/v1", timeout=120) as client,
          closing(sqlite3.connect(folder / "openai-batch.sqlite")) as db):
        batch_translate(folder, rows, BatchQueue(db, client, batch_size))


def batch_translate(folder, rows, queue):
    queue.retry_errors()
    queue.resume()
    failures = []
    remaining = rows
    while remaining:
        waiting = []
        for row in remaining:
            item = item_dir(folder, row)
            key = item.relative_to(folder).as_posix()
            try:
                done = translate_item(item, row, partial(queue.request, key), partial(queue.reject, key))
            except Exception as exc:
                failures.append(dict(dataset=row["dataset"], id=row["id"], error=safe_error(exc)))
                print(f"{key}: {failures[-1]['error']}", flush=True)
            else:
                if not done:
                    waiting.append(row)
        save(folder / "translation-failures.json", failures)
        if waiting and not queue.pending:
            raise RuntimeError("Incomplete items with no pending batch work")
        print(f"OpenAI Batch: {len(queue.pending)} ready requests, {len(waiting)} waiting items", flush=True)
        queue.flush()
        remaining = waiting
    if failures:
        raise ValueError(f"{len(failures)} incomplete items. See translation-failures.json and retry.")


def judge(folder, rows):
    prompts, comparisons = {}, []
    for row in rows:
        item = item_dir(folder, row)
        mode, make_prompt = judge_context(item, row)
        for method in METHODS:
            result = read(item / f"{method}.json")
            text = result["translation"]
            if (result["model"], result["source"], result["method"]) != (MODEL, row["source"], method) or not text:
                raise ValueError(f"{item}: unexpected translation for {method}")
            candidate = f"{row['dataset']}/{row['id']}/" + sha256(text.encode()).hexdigest()
            if candidate not in prompts:
                prompts[candidate] = make_prompt(text)
            comparisons.append(dict(dataset=row["dataset"], id=row["id"], source=row["source"],
                                    method=method, translation=text, candidate=candidate, context_mode=mode))
    order = list(prompts)
    random.Random(42).shuffle(order)
    with closing(sqlite3.connect(folder / "ratings.sqlite", timeout=30)) as db:
        init_ratings(db)
        ratings = score_candidates(db, "baze/" + JUDGE, JUDGE_SETTINGS,
                                   {k: prompts[k] for k in order}, interval=0.55, per_candidate_cache=True)
    for comparison in comparisons:
        score, model, _, fingerprint = ratings[comparison["candidate"]]
        comparison.update(score=score, requested_judge=JUDGE, returned_judge=model, fingerprint=fingerprint)
    write_csv(folder / "scores.csv", comparisons[0].keys(), comparisons)
    print(f"{len(prompts)} unique item-candidates scored for {len(comparisons)} item-method pairs.")


def report(folder, rows):
    expected = {(r["dataset"], r["id"], method) for r in rows for method in METHODS}
    scores = {}
    with (folder / "scores.csv").open(encoding="utf-8-sig", newline="") as stream:
        for r in csv.DictReader(stream):
            key = (r["dataset"], r["id"], r["method"])
            score = int(r["score"])
            if key in scores or key not in expected or not 1 <= score <= 5 or r["requested_judge"] != JUDGE:
                raise ValueError(f"Invalid, duplicate or unexpected rating: {key}")
            scores[key] = score
    if scores.keys() != expected:
        raise ValueError(f"Incomplete ratings: {len(scores)}/{len(expected)} item-method pairs")
    summary = []
    for group in [*DATASETS, "combined"]:
        members = [r for r in rows if group == "combined" or r["dataset"] == group]
        means = {m: mean(scores[r["dataset"], r["id"], m] for r in members) for m in METHODS}
        summary.append(dict(dataset=group, n=len(members), **means))
    write_csv(folder / "means.csv", summary[0].keys(), summary)
    print((folder / "means.csv").read_text(encoding="utf-8-sig").rstrip())
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("plan", "translate", "judge", "report", "run"))
    parser.add_argument("--run-dir", type=Path, default=HERE / "runs" / "ui-200")
    parser.add_argument("--batch-size", type=int, default=MAX_REQUESTS,
                        help="Maximum OpenAI requests per batch file (also split by file size)")
    args = parser.parse_args(argv)
    if not 1 <= args.batch_size <= MAX_REQUESTS:
        parser.error(f"--batch-size must be between 1 and {MAX_REQUESTS}")
    try:
        rows = load_targets()
        if args.stage == "plan":
            for dataset in DATASETS:
                print(f"{dataset}: {sum(r['dataset'] == dataset for r in rows)} targets")
            print(f"{len(rows)} targets x {len(METHODS)} methods = {len(rows)*len(METHODS)} translations "
                  f"(OpenAI Batch /v1/responses, {MODEL}, {EFFORT}); "
                  f"{JUDGE} scores 1-5 per unique candidate within each item.")
            return 0
        with open_run(args.run_dir, rows, create=args.stage in ("translate", "run")):
            if args.stage in ("translate", "run"):
                translate(args.run_dir, rows, args.batch_size)
            if args.stage in ("judge", "run"):
                judge(args.run_dir, rows)
            if args.stage in ("report", "run"):
                report(args.run_dir, rows)
    except Exception as exc:
        print(safe_error(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
