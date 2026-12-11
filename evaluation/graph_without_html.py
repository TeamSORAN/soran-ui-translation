"""Remove only marked_surrounding_html from the archived graph translation requests."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import sqlite3

from evaluation import context_control as control
from evaluation import pipeline as p
from evaluation.fresh_translation import dump

METHOD = "graph_without_html"
CACHE = control.RUNS / "eval-100-graph-without-html"
OUT = control.OUT / METHOD


def translation_inputs(baseline, excluded_fields=("marked_surrounding_html",)):
    prompts = {}
    for capture, folder in (("live", "ui-200"), ("dataset_snapshot", "ui-200-snapshot-supplement")):
        path = control.RUNS / folder / "openai-batch.sqlite"
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            for key, group in baseline.items():
                ref = group["graph_agent"]
                if ref["capture_source"] != capture:
                    continue
                rows = db.execute(
                    "SELECT line FROM requests WHERE item=? AND stage='Translate' AND answer=? AND error IS NULL",
                    (f"eval/{key}", ref["translation"]),
                ).fetchall()
                if len(rows) != 1:
                    raise ValueError(f"{key}: expected one matching archived graph translation")
                body = json.loads(rows[0][0])["body"]
                messages = body["input"]
                payload = json.loads(messages[-1]["content"])
                if (body["model"] != p.MODEL or body["reasoning"]["effort"] != p.EFFORT
                        or payload["english_source"] != ref["source"]
                        or dump(payload) != messages[-1]["content"] or not payload["marked_surrounding_html"]):
                    raise ValueError(f"{key}: unexpected archived request")
                for field in excluded_fields:
                    del payload[field]
                messages[-1]["content"] = dump(payload)
                prompts[key] = messages
    if prompts.keys() != baseline.keys():
        raise ValueError("Missing archived graph prompts")
    return prompts


def report(baseline, translations):
    rows = []
    for key, group in sorted(baseline.items()):
        ref, new = group["graph_agent"], group[METHOD]
        rows.append(dict(id=key, source=ref["source"], graph_translation=ref["translation"],
                         graph_score=int(ref["score"]), without_html_translation=new["translation"],
                         without_html_score=int(new["score"]), delta=int(new["score"])-int(ref["score"]),
                         context_mode=new["context_mode"], capture_source=new["capture_source"],
                         judge=new["returned_judge"], judge_fingerprint=new["fingerprint"],
                         score_origin="archived" if any(r["translation"] == new["translation"]
                                                       for m, r in group.items() if m != METHOD) else "new",
                         translation_tokens=translations[key]["usage"]["total_tokens"]))
    if len(rows) != 100 or any(not 1 <= r["without_html_score"] <= 5 for r in rows):
        raise ValueError("Incomplete scores")
    OUT.mkdir(parents=True, exist_ok=True)
    p.write_csv(OUT / "paired.csv", rows[0].keys(), rows)
    scores = [r["without_html_score"] for r in rows]
    summary = dict(n=len(rows), graph_mean=sum(r["graph_score"] for r in rows)/len(rows),
                   without_html_mean=sum(scores)/len(rows), improved=sum(r["delta"] > 0 for r in rows),
                   tied=sum(r["delta"] == 0 for r in rows), declined=sum(r["delta"] < 0 for r in rows),
                   identical_to_graph=sum(r["graph_translation"] == r["without_html_translation"] for r in rows),
                   score_distribution=dict(sorted(Counter(scores).items())),
                   score_origin=dict(Counter(r["score_origin"] for r in rows)),
                   final_translation_tokens=sum(r["translation_tokens"] for r in rows))
    p.save(OUT / "summary.json", summary)
    print(json.dumps(summary), flush=True)


def translate_all(baseline, prompts, cache):
    cache.mkdir(parents=True, exist_ok=True)

    def run(key):
        return control.translate(key, prompts[key], baseline[key]["graph_agent"]["source"], cache=cache)

    first, *rest = sorted(prompts)
    translations = {first: run(first)}
    with ThreadPoolExecutor(max_workers=6) as pool:
        for key, result in zip(rest, pool.map(run, rest)):
            translations[key] = result
            if len(translations) % 10 == 0:
                print(f"Translated {len(translations)}/100", flush=True)
    return translations


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Validate archived prompts offline")
    args = parser.parse_args()
    baseline, judge_inputs = control.prepare()
    prompts = translation_inputs(baseline)
    print(f"Verified {len(prompts)} graph prompts and their archived judge contexts", flush=True)
    if args.check:
        return
    translations = translate_all(baseline, prompts, CACHE)
    control.score(baseline, judge_inputs, translations, method=METHOD, cache=CACHE)
    report(baseline, translations)


if __name__ == "__main__":
    main()
