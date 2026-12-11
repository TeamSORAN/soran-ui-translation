"""Compare context alone, page descriptions, element descriptions, and both."""

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json

from evaluation import context_control as control
from evaluation import context_plus_functions as both
from evaluation import pipeline as p

KINDS = ("page", "element")
OUT = control.OUT / "context_split_functions"
CACHE = control.RUNS / "eval-100-context-split-functions"


def prepare():
    baseline, inputs, combined, fields = both.prepare()
    refs = control.records(both.OUT / "paired.csv")
    if len(refs) != 100 or {r["id"] for r in refs} != set(inputs):
        raise ValueError("Combined condition item IDs differ from the controls")
    prompts = {kind: {} for kind in KINDS}
    for ref in refs:
        key = ref["id"]
        group = baseline[key]
        context = group[control.METHOD]
        old = p.read(both.CACHE / f"{key}.json")
        digest = sha256(json.dumps([p.MODEL, p.EFFORT, combined[key]], ensure_ascii=False).encode()).hexdigest()
        candidate = f"{control.DATASET}/{key}/" + sha256(old["translation"].encode()).hexdigest()
        messages, template = inputs[key]
        judge = [dict(role="user", content=template.replace("__CANDIDATE__", old["translation"]))]
        if (old["prompt_sha256"] != digest or ref["source"] != context["source"] or
                old["translation"] != ref["plus_functions_translation"] or
                ref["context_translation"] != context["translation"] or ref["context_score"] != context["score"] or
                control.judge_fingerprint(candidate, judge) != ref["fingerprint"]):
            raise ValueError(f"{key}: combined condition mismatch")
        group["both"] = dict(translation=old["translation"], score=int(ref["plus_functions_score"]),
                             fingerprint=ref["fingerprint"], returned_judge=p.JUDGE)
        for kind in KINDS:
            name = f"interpreted_{kind}_functions"
            suffix = json.dumps({name: fields[key][name]}, indent=2, ensure_ascii=False)
            prompts[kind][key] = [*messages[:-1], {**messages[-1], "content": messages[-1]["content"] + "\n\n" + suffix}]
    return baseline, inputs, prompts, fields


def report(baseline, fields):
    rows = []
    for key, group in sorted(baseline.items()):
        row = dict(id=key, source=group[control.METHOD]["source"])
        for label, method in (("context", control.METHOD), ("page", "page"), ("element", "element"), ("both", "both")):
            result = group[method]
            score = int(result["score"])
            if not 1 <= score <= 5 or result["returned_judge"] != p.JUDGE:
                raise ValueError(f"{key}: invalid {method} score")
            row.update({label + "_translation": result["translation"], label + "_score": score,
                        label + "_fingerprint": result["fingerprint"]})
        row.update({name: "\n".join(lines) for name, lines in fields[key].items()})
        rows.append(row)
    focus = [r for r in rows if r["both_score"] != r["context_score"]]
    if len(rows) != 100 or len(focus) != 11:
        raise ValueError("Unexpected number of paired items")
    OUT.mkdir(parents=True, exist_ok=True)
    for path, subset in (("paired.csv", rows), ("changed-11.csv", focus)):
        p.write_csv(OUT / path, rows[0].keys(), subset)
    summary = {}
    for label in ("context", *KINDS, "both"):
        diffs = [r[label+"_score"] - r["context_score"] for r in rows]
        summary[label] = dict(mean=sum(r[label+"_score"] for r in rows)/len(rows),
                              improved=sum(d>0 for d in diffs), tied=diffs.count(0), declined=sum(d<0 for d in diffs))
    p.save(OUT / "summary.json", summary)
    print(json.dumps(summary), flush=True)


def main():
    baseline, inputs, prompts, fields = prepare()
    print("Verified baseline, both-function prompts and archived graph requests for 100 matched items.", flush=True)
    for kind in KINDS:
        (CACHE / kind).mkdir(parents=True, exist_ok=True)
    jobs = [(kind, key) for key in sorted(baseline) for kind in KINDS]
    results = {kind: {} for kind in KINDS}

    def run(job):
        kind, key = job
        return control.translate(key, prompts[kind][key], baseline[key][control.METHOD]["source"], cache=CACHE / kind)

    kind, key = jobs[0]
    results[kind][key] = run(jobs[0])
    with ThreadPoolExecutor(max_workers=6) as pool:
        for n, ((kind, key), result) in enumerate(zip(jobs[1:], pool.map(run, jobs[1:])), start=2):
            results[kind][key] = result
            if n % 20 == 0:
                print(f"Translated {n}/200", flush=True)
    for kind in KINDS:
        print(f"Blind scoring: {kind}", flush=True)
        control.score(baseline, inputs, results[kind], method=kind, cache=CACHE)
    report(baseline, fields)


if __name__ == "__main__":
    main()
