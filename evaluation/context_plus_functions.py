"""Add only archived page/element function descriptions to the context-only control."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
from hashlib import sha256
import json
import sqlite3

from evaluation import context_control as control
from evaluation import pipeline as p
from evaluation.fresh_translation import graph_messages, translation_input

METHOD = "context_plus_functions"
CACHE = control.RUNS / "eval-100-context-plus-functions"
OUT = control.OUT / METHOD


def prepare():
    baseline, inputs = control.prepare()
    refs = [r for r in control.records(control.OUT / "scores.csv") if r["method"] == control.METHOD]
    if len(refs) != 100 or {r["id"] for r in refs} != set(inputs):
        raise ValueError("Expected the 100 paired context-only ratings")
    functions, prompts = {}, {}
    with ExitStack() as stack:
        databases = {}
        for ref in refs:
            key = ref["id"]
            messages, template = inputs[key]
            old = p.read(control.CACHE / f"{key}.json")
            digest = sha256(json.dumps([p.MODEL, p.EFFORT, messages], ensure_ascii=False).encode()).hexdigest()
            judge = [dict(role="user", content=template.replace("__CANDIDATE__", ref["translation"]))]
            if (old["prompt_sha256"] != digest or old["translation"] != ref["translation"] or
                    control.judge_fingerprint(ref["candidate"], judge) != ref["fingerprint"]):
                raise ValueError(f"{key}: context control mismatch")
            baseline[key][control.METHOD] = ref
            folder = control.RUNS / {"live": "ui-200", "dataset_snapshot": "ui-200-snapshot-supplement"}[ref["capture_source"]]
            if folder not in databases:
                databases[folder] = stack.enter_context(closing(sqlite3.connect(
                    (folder / "openai-batch.sqlite").as_uri() + "?mode=ro", uri=True)))
            item = folder / "eval" / key
            data = translation_input(p.read(item / "capture/history.json"), p.read(item / "graph.json"))
            body = dict(model=p.MODEL, reasoning=dict(effort=p.EFFORT), input=graph_messages("Translate", data), store=False)
            request_id = sha256(json.dumps([f"eval/{key}", "Translate", body], sort_keys=True,
                                           ensure_ascii=False).encode()).hexdigest()
            record = databases[folder].execute("SELECT line,answer FROM requests WHERE id=?", (request_id,)).fetchone()
            if not record or json.loads(record[0])["body"] != body or record[1] != baseline[key]["graph_agent"]["translation"]:
                raise ValueError(f"{key}: graph request mismatch")
            fields = {f"interpreted_{kind}_functions": [row[f"{kind}_function"] for row in data[f"interpreted_{kind}_functions"]]
                      for kind in ("page", "element")}
            if not fields["interpreted_page_functions"] or not all(
                    isinstance(s, str) and s.strip() for descriptions in fields.values() for s in descriptions):
                raise ValueError(f"{key}: invalid function descriptions")
            functions[key] = fields
            prompts[key] = [*messages[:-1], {**messages[-1], "content": messages[-1]["content"] + "\n\n" +
                                             json.dumps(fields, ensure_ascii=False, indent=2)}]
    return baseline, inputs, prompts, functions


def report(baseline, functions, translations):
    rows = []
    for key, group in sorted(baseline.items()):
        ref, new = group[control.METHOD], group[METHOD]
        before, after = int(ref["score"]), int(new["score"])
        if not (1 <= before <= 5 and 1 <= after <= 5 and new["returned_judge"] == p.JUDGE):
            raise ValueError(f"{key}: invalid score or judge")
        rows.append(dict(id=key, source=ref["source"], context_translation=ref["translation"], context_score=before,
                         plus_functions_translation=new["translation"], plus_functions_score=after, delta=after-before,
                         score_origin="shared" if any(r["translation"] == new["translation"] for m,r in group.items()
                                                      if m != METHOD) else "new",
                         context_mode=ref["context_mode"], fingerprint=new["fingerprint"],
                         **{k: "\n".join(v) for k,v in functions[key].items()}))
    OUT.mkdir(parents=True, exist_ok=True)
    p.write_csv(OUT / "paired.csv", rows[0].keys(), rows)
    diffs = [r["delta"] for r in rows]
    summary = dict(n=len(rows), context_mean=sum(r["context_score"] for r in rows)/len(rows),
                   plus_functions_mean=sum(r["plus_functions_score"] for r in rows)/len(rows),
                   improved=sum(d>0 for d in diffs), tied=diffs.count(0), declined=sum(d<0 for d in diffs),
                   identical=sum(r["context_translation"] == r["plus_functions_translation"] for r in rows),
                   score_origin=dict(Counter(r["score_origin"] for r in rows)),
                   translation_tokens=sum(r["usage"]["total_tokens"] for r in translations.values()))
    p.save(OUT / "summary.json", summary)
    print(json.dumps(summary), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Verify archived inputs offline")
    args = parser.parse_args()
    baseline, inputs, prompts, functions = prepare()
    print(f"Verified {len(prompts)} paired control prompts and original graph requests", flush=True)
    if args.check:
        return
    CACHE.mkdir(parents=True, exist_ok=True)

    def run(key):
        return control.translate(key, prompts[key], baseline[key][control.METHOD]["source"], cache=CACHE)

    first, *rest = sorted(prompts)
    translations = {first: run(first)}
    with ThreadPoolExecutor(max_workers=6) as pool:
        for key, result in zip(rest, pool.map(run, rest)):
            translations[key] = result
            if len(translations) % 10 == 0:
                print(f"Translated {len(translations)}/100", flush=True)
    control.score(baseline, inputs, translations, method=METHOD, cache=CACHE)
    report(baseline, functions, translations)


if __name__ == "__main__":
    main()
