"""Translate the archived 100 graph items without their explicit interaction records."""

from evaluation import context_control as control
from evaluation import pipeline as p
from evaluation.graph_without_html import translate_all, translation_inputs

EXCLUDED = ("observed_transitions", "additional_observations", "observed_changes")
OUT = control.OUT / "graph_without_observations"
CACHE = control.RUNS / "eval-100-graph-without-observations"


def main():
    refs = [r for r in control.records(control.BASE / "scores.csv")
            if r["dataset"] == control.DATASET and r["method"] == "graph_agent"]
    baseline = {r["id"]: {"graph_agent": r} for r in refs}
    target_ids = {r["id"] for r in p.load_targets() if r["dataset"] == control.DATASET}
    if len(refs) != 100 or set(baseline) != target_ids:
        raise ValueError("Expected one archived graph translation per target")
    prompts = translation_inputs(baseline, EXCLUDED)
    translations = translate_all(baseline, prompts, CACHE)
    rows = []
    for key, result in sorted(translations.items()):
        ref = baseline[key]["graph_agent"]
        rows.append(dict(id=key, source=ref["source"], graph_translation=ref["translation"],
                         without_observations_translation=result["translation"],
                         translation_tokens=result["usage"]["total_tokens"]))
    OUT.mkdir(parents=True, exist_ok=True)
    p.write_csv(OUT / "translations.csv", rows[0].keys(), rows)
    print(f"Saved {len(rows)} translations", flush=True)


if __name__ == "__main__":
    main()
