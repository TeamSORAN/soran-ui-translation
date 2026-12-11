"""Score the saved graph ablation translations and export a paired three-way comparison."""

from collections import Counter
from contextlib import closing
from hashlib import sha256
from itertools import combinations
import sqlite3

from evaluation import context_control as control
from evaluation import graph_without_html as html
from evaluation import graph_without_observations as obs
from evaluation import pipeline as p

METHODS = ("graph", "without_html", "without_observations")


def by_id(path, baseline):
    rows = control.records(path)
    indexed = {r["id"]: r for r in rows}
    if len(rows) != len(baseline) or indexed.keys() != baseline.keys():
        raise ValueError(f"Item IDs differ in {path}")
    return indexed


def other_ratings():
    # These two controls used the same item-scoped judge fingerprint.
    ratings = {}
    for cache in (control.CACHE, control.RUNS / "eval-100-context-plus-functions"):
        path = cache / "ratings.sqlite"
        if path.exists():
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
                ratings.update(db.execute(
                    "SELECT fingerprint,score FROM ratings WHERE returned_model=?", (p.JUDGE,)))
    return ratings


def main():
    baseline, inputs = control.prepare()
    no_html = by_id(html.OUT / "paired.csv", baseline)
    no_obs = by_id(obs.OUT / "translations.csv", baseline)
    archived = other_ratings()
    translations, rows = {}, []
    for key, group in sorted(baseline.items()):
        ref, h, o = group["graph_agent"], no_html[key], no_obs[key]
        result = p.read(obs.CACHE / f"{key}.json")
        if (any(r["source"] != ref["source"] or r["graph_translation"] != ref["translation"] for r in (h, o))
                or h["graph_score"] != ref["score"] or h["judge"] != p.JUDGE
                or result["translation"] != o["without_observations_translation"] or result["id"] != key):
            raise ValueError(f"{key}: inconsistent item data")
        translations[key] = result
        for method, text in (("without_html", h["without_html_translation"]),
                             ("without_observations", result["translation"])):
            candidate = f"{control.DATASET}/{key}/" + sha256(text.encode()).hexdigest()
            messages = [dict(role="user", content=inputs[key][1].replace("__CANDIDATE__", text))]
            fingerprint = control.judge_fingerprint(candidate, messages)
            if method == "without_html":
                if fingerprint != h["judge_fingerprint"]:
                    raise ValueError(f"{key}: inconsistent no-HTML judge prompt")
                score = int(h["without_html_score"])
            elif fingerprint in archived:
                score = archived[fingerprint]
            else:
                continue
            group["archived_" + method] = dict(translation=text, fingerprint=fingerprint,
                                               returned_judge=p.JUDGE, score=score)
        rows.append(dict(id=key, source=ref["source"], graph_translation=ref["translation"],
                         graph_score=int(ref["score"]), without_html_translation=h["without_html_translation"],
                         without_html_score=int(h["without_html_score"]), without_observations_translation=result["translation"],
                         score_origin="archived" if any(r["translation"] == result["translation"]
                                                       for r in group.values()) else "new"))

    control.score(baseline, inputs, translations, method=METHODS[-1], cache=obs.CACHE)
    for row in rows:
        rated = baseline[row["id"]][METHODS[-1]]
        row.update(without_observations_score=int(rated["score"]), judge=rated["returned_judge"],
                   judge_fingerprint=rated["fingerprint"], context_mode=rated["context_mode"])
        if row["judge"] != p.JUDGE or not all(1 <= row[m + "_score"] <= 5 for m in METHODS):
            raise ValueError(f"Invalid score or judge for {row['id']}")
    summary = dict(n=len(rows), judge=p.JUDGE, methods={}, comparisons={},
                   score_origin=dict(Counter(r["score_origin"] for r in rows)))
    for method in METHODS:
        scores = [r[method + "_score"] for r in rows]
        summary["methods"][method] = dict(mean=sum(scores)/len(scores), distribution=dict(sorted(Counter(scores).items())))
    for first, second in combinations(METHODS, 2):
        diffs = [r[second + "_score"] - r[first + "_score"] for r in rows]
        summary["comparisons"][f"{second}_vs_{first}"] = dict(mean_delta=sum(diffs)/len(diffs),
            higher=sum(d > 0 for d in diffs), tied=diffs.count(0), lower=sum(d < 0 for d in diffs))
    p.write_csv(obs.OUT / "paired.csv", rows[0].keys(), rows)
    p.save(obs.OUT / "summary.json", summary)
    print(summary, flush=True)


if __name__ == "__main__":
    main()
