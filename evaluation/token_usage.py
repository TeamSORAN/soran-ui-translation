"""Export per-item and dataset usage from provider responses in a ui-200 run."""

import argparse
from collections import Counter, defaultdict
from contextlib import closing
import csv
import json
from pathlib import Path
import sqlite3

from evaluation.pipeline import DATASETS, HERE, METHODS, item_dir, load_targets


def read_calls(folder):
    names = {short: name for name, short in DATASETS.items()}
    batch = folder / "openai-batch.sqlite"
    if batch.is_file():
        with closing(sqlite3.connect(batch.as_uri() + "?mode=ro", uri=True)) as db:
            for item, stage, raw in db.execute("""
                SELECT requests.item, requests.stage, results.raw
                FROM results JOIN requests ON results.id = requests.id
            """):
                short, item_id = item.split("/")
                body = (json.loads(raw).get("response") or {}).get("body") or {}
                yield (names[short], item_id), stage, body.get("usage") or {}

    ratings = folder / "ratings.sqlite"
    if ratings.is_file():
        with closing(sqlite3.connect(ratings.as_uri() + "?mode=ro", uri=True)) as db:
            for candidate, usage in db.execute("SELECT candidate, usage FROM judge_calls"):
                dataset, item_id, _ = candidate.split("/")
                yield (dataset, item_id), "judge", json.loads(usage or "{}") or {}


def write_table(path, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)


def export(folder):
    folder = folder.resolve()
    if not (folder / "protocol.json").is_file():
        raise ValueError(f"No run manifest in {folder}")
    targets = load_targets()
    lookup = {(r["dataset"], r["id"]): r for r in targets}
    totals = defaultdict(Counter)
    by_stage = defaultdict(Counter)
    for key, stage, usage in read_calls(folder):
        if key not in lookup:
            raise ValueError(f"Unknown item in provider records: {key}")
        values = (usage.get("input_tokens", usage.get("prompt_tokens")),
                  usage.get("output_tokens", usage.get("completion_tokens")),
                  usage.get("total_tokens"))
        counts = Counter(responses=1)
        if all(isinstance(n, int) and n >= 0 for n in values):
            counts.update(dict(zip(("input_tokens", "output_tokens", "total_tokens"), values)))
        else:
            counts["responses_without_usage"] = 1
        totals[key].update(counts)
        by_stage[key[0], key[1], stage].update(counts)

    columns = ("responses", "responses_without_usage", "input_tokens", "output_tokens", "total_tokens")

    def fields(counts):
        return {col: counts[col] for col in columns}

    items, summary = [], []
    for key, row in lookup.items():
        item = item_dir(folder, row)
        items.append(dict(dataset=key[0], id=key[1], source=row["source"],
                          completed_translations=sum((item / f"{m}.json").exists() for m in METHODS),
                          **fields(totals[key])))
    for dataset in [*DATASETS, "combined"]:
        group = [r for r in items if dataset == "combined" or r["dataset"] == dataset]
        summary.append(dict(dataset=dataset, items=len(group),
                            completed_translations=sum(r["completed_translations"] for r in group),
                            **{col: sum(r[col] for r in group) for col in columns}))
    write_table(folder / "tokens-by-item.csv", items)
    write_table(folder / "tokens-by-dataset.csv", summary)
    stages = [dict(dataset=d, id=i, stage=s, **fields(c))
              for (d, i, s), c in sorted(by_stage.items())]
    with (folder / "tokens-by-stage.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=("dataset", "id", "stage", *columns))
        writer.writeheader()
        writer.writerows(stages)
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, default=HERE / "runs" / "ui-200")
    for row in export(parser.parse_args().run_dir):
        print(row)
