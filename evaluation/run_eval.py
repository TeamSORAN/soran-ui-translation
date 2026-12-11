"""Unified CLI for OpenAI API evaluation & context export under capstone-ui-translation."""

from __future__ import annotations

import argparse
from hashlib import sha256
import json
import math
import os
import random
import sys
import threading
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from evaluation.dom_context import (  # noqa: E402
    build_blind_dom_judge_messages,
    build_blind_static_judge_messages,
    build_item_context,
    build_prior_qa_messages,
    parse_score,
    parse_translation,
)
from evaluation.openai_client import (  # noqa: E402
    DEFAULT_DATASET,
    call_openai,
    read_setting_from_env,
    resolve_openai_api_key,
)


def load_jsonl_resilient(path: Path) -> list[dict]:
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


def save_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _load_dataset_rows(dataset_path: Path, limit: int | None = None) -> tuple[Path, list[dict]]:
    dataset_path = dataset_path.resolve()
    rows = [json.loads(l) for l in dataset_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    if limit is not None and limit > 0:
        rows = rows[:limit]
    return dataset_path.parent, rows


def _parse_effort(raw: str | None) -> str | None:
    val = (raw or "").strip().lower()
    if val in ("none", "off", "null", ""):
        return None if val in ("none", "off", "null") else None
    return val


def _exact_sign_test_two_sided(wins: int, losses: int) -> float | None:
    n = wins + losses
    if n == 0:
        return None
    k = min(wins, losses)
    tail = sum(math.comb(n, i) for i in range(0, k + 1)) / (2**n)
    return min(1.0, 2.0 * tail)


def _paired_t_stat(diffs: list[float]) -> float | None:
    n = len(diffs)
    if n < 2:
        return None
    mean_d = sum(diffs) / n
    var = sum((d - mean_d) ** 2 for d in diffs) / (n - 1)
    if var == 0:
        return None
    return round(mean_d / math.sqrt(var / n), 4)


def compute_judge_summary(
    rows: list[dict],
    results_by_key: dict[tuple[str, str], dict],
    *,
    mode: str,
    model: str,
    api_mode: str,
    reasoning_effort: str | None,
    key_source: str,
    context_modes: dict[str, str] | None = None,
) -> dict:
    prior_scores, graph_scores, deltas = [], [], []
    prior_hist, graph_hist = Counter(), Counter()
    wins, ties, losses = 0, 0, 0
    by_cat = defaultdict(lambda: {"n": 0, "prior": [], "graph": [], "wins": 0, "ties": 0, "losses": 0})
    by_diff = defaultdict(lambda: {"n": 0, "prior": [], "graph": [], "wins": 0, "ties": 0, "losses": 0})
    paired_rows = []
    usage_tot = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}

    for r in rows:
        iid = r["id"]
        pr = results_by_key.get((iid, "prior_work"))
        gr = results_by_key.get((iid, "graph_agent"))
        for rec in (pr, gr):
            if rec and rec.get("usage"):
                for k in usage_tot:
                    usage_tot[k] += int(rec["usage"].get(k) or 0)
        if not pr or not gr or pr.get("status") != "ok" or gr.get("status") != "ok":
            continue
        ps = int(pr["score"])
        gs = int(gr["score"])
        d = gs - ps
        prior_scores.append(ps)
        graph_scores.append(gs)
        deltas.append(d)
        prior_hist[str(ps)] += 1
        graph_hist[str(gs)] += 1
        if d > 0:
            wins += 1
        elif d < 0:
            losses += 1
        else:
            ties += 1

        for bucket, key in ((by_cat, r["category"]), (by_diff, r.get("difference_category", "unknown"))):
            bucket[key]["n"] += 1
            bucket[key]["prior"].append(ps)
            bucket[key]["graph"].append(gs)
            if d > 0:
                bucket[key]["wins"] += 1
            elif d < 0:
                bucket[key]["losses"] += 1
            else:
                bucket[key]["ties"] += 1

        paired_rows.append({
            "id": iid,
            "site": r["site"],
            "category": r["category"],
            "difference_category": r.get("difference_category"),
            "source": r["source"],
            "prior_translation": pr["translation"],
            "graph_translation": gr["translation"],
            "blind_prior_score": ps,
            "blind_graph_score": gs,
            "delta": d,
            "prior_rationale": (pr.get("raw_response") or "").strip(),
            "graph_rationale": (gr.get("raw_response") or "").strip(),
        })

    def summarize_group(grp):
        out = {}
        for k, v in sorted(grp.items(), key=lambda kv: -kv[1]["n"]):
            n = v["n"]
            pm = round(sum(v["prior"]) / n, 3) if n else None
            gm = round(sum(v["graph"]) / n, 3) if n else None
            out[k] = {
                "n": n,
                "prior_mean": pm,
                "graph_mean": gm,
                "mean_delta": round(gm - pm, 3) if n else None,
                "graph_wins": v["wins"],
                "ties": v["ties"],
                "prior_wins": v["losses"],
            }
        return out

    n_valid = len(paired_rows)
    p_mean = round(sum(prior_scores) / n_valid, 3) if n_valid else None
    g_mean = round(sum(graph_scores) / n_valid, 3) if n_valid else None
    mode_counts = Counter(context_modes.values()) if context_modes is not None else Counter({mode: len(rows)})
    evidence = (
        [
            "pre_click_html_fragment_pm512_chars",
            "observed_url_and_dom_changes_from_history",
            "post_click_visible_dom_s1_view_html",
        ]
        if mode_counts["dom"]
        else ["pre_click_html_fragment_pm512_chars"]
    )
    return {
        "evaluated_at": datetime.now(UTC).isoformat(),
        "protocol": f"blind_pointwise_{mode}_judge",
        "items_by_context_mode": dict(mode_counts),
        "evidence_included": evidence,
        "excluded_to_prevent_circularity": ["interpreted_page_functions", "interpreted_element_functions"],
        "api_mode": api_mode,
        "model": model,
        "reasoning_effort": reasoning_effort,
        "api_key_source": key_source,
        "total_items": len(rows),
        "valid_paired_items": n_valid,
        "prior_work_mean_score": p_mean,
        "graph_agent_mean_score": g_mean,
        "mean_delta_graph_minus_prior": round(g_mean - p_mean, 3) if n_valid else None,
        "paired_outcomes": {
            "graph_wins": wins,
            "ties": ties,
            "prior_wins": losses,
            "non_tie_win_rate": round(wins / (wins + losses), 4) if (wins + losses) else None,
            "exact_sign_test_p_value": _exact_sign_test_two_sided(wins, losses),
            "paired_t_stat": _paired_t_stat(deltas),
        },
        "score_distribution": {
            "prior_work": {str(s): prior_hist.get(str(s), 0) for s in range(1, 6)},
            "graph_agent": {str(s): graph_hist.get(str(s), 0) for s in range(1, 6)},
        },
        "by_category": summarize_group(by_cat),
        "by_difference_category": summarize_group(by_diff),
        "token_totals": usage_tot,
        "prior_wins_cases": [x for x in paired_rows if x["delta"] < 0],
        "largest_graph_gains": sorted([x for x in paired_rows if x["delta"] >= 2], key=lambda x: -x["delta"])[:15],
    }


def cmd_export_contexts(args: argparse.Namespace) -> int:
    dataset_root, rows = _load_dataset_rows(args.dataset, args.limit)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8") as stream:
        for r in rows:
            ctx = build_item_context(
                dataset_root,
                r,
                pre_window=args.pre_window,
                s1_max_chars=args.s1_max_chars,
                mode=args.mode,
            )
            stream.write(json.dumps(ctx, ensure_ascii=False) + "\n")
    print(f"Exported {len(rows)} {args.mode} contexts -> {args.output}")
    return 0


def _load_prediction_map(path: Path | None) -> dict[str, str]:
    if path is None:
        return {}
    out = {}
    for rec in load_jsonl_resilient(path):
        if rec.get("status") == "ok" and rec.get("translation"):
            out[rec["id"]] = rec["translation"]
    return out


def cmd_judge(args: argparse.Namespace) -> int:
    dataset_root, rows = _load_dataset_rows(args.dataset, args.limit)
    model = args.model or read_setting_from_env("OPENAI_MODEL", "gpt-6.2-sol", args.env_file)
    effort_raw = args.reasoning_effort or read_setting_from_env("OPENAI_REASONING_EFFORT", "low", args.env_file)
    effort = _parse_effort(effort_raw)
    if args.dry_run:
        key_source = "dry_run"
    else:
        _, key_source = resolve_openai_api_key(args.env_file)

    contexts = {
        r["id"]: build_item_context(dataset_root, r, pre_window=args.pre_window,
                                    s1_max_chars=args.s1_max_chars, mode=args.mode)
        for r in rows
    }
    prior_map = _load_prediction_map(args.prior_predictions)
    graph_map = _load_prediction_map(args.graph_predictions)

    existing = {}
    if not args.dry_run:
        existing = {
            (rec["id"], rec["system"]): rec
            for rec in load_jsonl_resilient(args.output)
            if rec.get("status") == "ok" and rec.get("score") in (1, 2, 3, 4, 5)
        }

    jobs = []
    for r in rows:
        iid = r["id"]
        ctx = contexts[iid]
        builder = build_blind_dom_judge_messages if ctx["context_mode"] == "dom" else build_blind_static_judge_messages
        p_tr = prior_map.get(iid, r["prior_translation"])
        g_tr = graph_map.get(iid, r["graph_translation"])
        for sys_name, tr in (("prior_work", p_tr), ("graph_agent", g_tr)):
            msgs = builder(ctx, tr)
            signature = json.dumps([args.mode, model, args.api_mode, effort, msgs], ensure_ascii=False)
            fingerprint = sha256(signature.encode()).hexdigest()
            prior = existing.get((iid, sys_name))
            if prior and prior.get("fingerprint") == fingerprint:
                continue
            existing.pop((iid, sys_name), None)
            jobs.append({"id": iid, "system": sys_name, "translation": tr, "messages": msgs,
                         "context_mode": ctx["context_mode"], "fingerprint": fingerprint})

    random.Random(42).shuffle(jobs)
    print(
        f"Blind {args.mode} judge starting: {len(jobs)} todo (cached={len(existing)}) "
        f"model={model} api_mode={args.api_mode} effort={effort} key_source={key_source}",
        flush=True,
    )

    if args.dry_run:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("w", encoding="utf-8") as stream:
            for j in jobs:
                stream.write(json.dumps({**j, "status": "dry_run"}, ensure_ascii=False) + "\n")
        print(f"Dry-run wrote {len(jobs)} prompts -> {args.output}")
        return 0

    def run_job(job: dict) -> dict:
        ctx = contexts[job["id"]]
        msgs = job["messages"]
        t0 = monotonic()
        last_resp = None
        last_score = None
        last_err = None
        for parse_try in range(2):
            try:
                resp = call_openai(
                    msgs,
                    model=model,
                    api_mode=args.api_mode,
                    reasoning_effort=effort,
                    env_file=args.env_file,
                    timeout=args.timeout,
                )
                last_resp = resp
                sc = parse_score(resp["text"])
                if sc is not None:
                    last_score = sc
                    break
                last_err = f"parse_error (try {parse_try + 1}): {resp['text'][-160:]!r}"
            except Exception as exc:  # noqa: BLE001
                last_err = str(exc)[:300]
                if parse_try == 0:
                    continue
        status = "ok" if last_score is not None else ("parse_error" if last_resp is not None else "api_error")
        return {
            "id": job["id"],
            "system": job["system"],
            "site": ctx["site"],
            "category": ctx["category"],
            "difference_category": ctx.get("difference_category"),
            "source": ctx["source"],
            "translation": job["translation"],
            "context_mode": job["context_mode"],
            "fingerprint": job["fingerprint"],
            "status": status,
            "score": last_score,
            "raw_response": (last_resp or {}).get("text", ""),
            "model": (last_resp or {}).get("model"),
            "usage": (last_resp or {}).get("usage"),
            "error": None if status == "ok" else last_err,
            "seconds": round(monotonic() - t0, 3),
        }

    if jobs:
        lock = threading.Lock()
        done = 0
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("a", encoding="utf-8") as stream:
            with ThreadPoolExecutor(max_workers=args.workers) as ex:
                for res in (fut.result() for fut in as_completed([ex.submit(run_job, j) for j in jobs])):
                    done += 1
                    with lock:
                        if res["status"] == "ok":
                            existing[(res["id"], res["system"])] = res
                        stream.write(json.dumps(res, ensure_ascii=False) + "\n")
                        stream.flush()
                    if done % 20 == 0 or done == len(jobs):
                        ok_n = sum(1 for v in existing.values() if v.get("status") == "ok")
                        print(f"  Progress {done}/{len(jobs)} (ok={ok_n}/{len(rows) * 2})", flush=True)

    summary = compute_judge_summary(
        rows,
        existing,
        mode=args.mode,
        model=model,
        api_mode=args.api_mode,
        reasoning_effort=effort,
        key_source=key_source,
        context_modes={iid: ctx["context_mode"] for iid, ctx in contexts.items()},
    )
    save_json(args.summary, summary)
    print(json.dumps({k: v for k, v in summary.items() if k not in ("prior_wins_cases", "largest_graph_gains")}, ensure_ascii=False, indent=2))
    return 0 if summary["valid_paired_items"] == len(rows) else 1


def cmd_translate_prior(args: argparse.Namespace) -> int:
    dataset_root, rows = _load_dataset_rows(args.dataset, args.limit)
    model = args.model or read_setting_from_env("OPENAI_MODEL", "gpt-6.2-sol", args.env_file)
    effort = _parse_effort(args.reasoning_effort or read_setting_from_env("OPENAI_REASONING_EFFORT", "low", args.env_file))
    if not args.dry_run:
        resolve_openai_api_key(args.env_file)

    contexts = {r["id"]: build_item_context(dataset_root, r, pre_window=128) for r in rows}
    existing = {}
    if not args.dry_run:
        existing = {rec["id"]: rec for rec in load_jsonl_resilient(args.output) if rec.get("status") == "ok"}

    todo = [r for r in rows if r["id"] not in existing]
    print(f"translate-prior: {len(todo)} todo (cached={len(existing)}) model={model} api_mode={args.api_mode}", flush=True)

    if args.dry_run:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("w", encoding="utf-8") as stream:
            for r in todo:
                ctx = contexts[r["id"]]
                stream.write(json.dumps({
                    "id": r["id"],
                    "site": r["site"],
                    "source": r["source"],
                    "status": "dry_run",
                    "messages": build_prior_qa_messages(ctx["preclick_html_128"]),
                }, ensure_ascii=False) + "\n")
        print(f"Dry-run wrote {len(todo)} prior-work prompts -> {args.output}")
        return 0

    def run_one(r: dict) -> dict:
        ctx = contexts[r["id"]]
        msgs = build_prior_qa_messages(ctx["preclick_html_128"])
        t0 = monotonic()
        try:
            resp = call_openai(msgs, model=model, api_mode=args.api_mode, reasoning_effort=effort, env_file=args.env_file, timeout=args.timeout)
            ko = parse_translation(resp["text"])
            return {
                "id": r["id"],
                "site": r["site"],
                "source": r["source"],
                "status": "ok" if ko else "parse_error",
                "translation": ko or "",
                "raw_response": resp["text"],
                "model": resp["model"],
                "usage": resp["usage"],
                "seconds": round(monotonic() - t0, 3),
            }
        except Exception as exc:  # noqa: BLE001
            return {"id": r["id"], "site": r["site"], "source": r["source"], "status": "api_error", "error": str(exc)[:300], "seconds": round(monotonic() - t0, 3)}

    if todo:
        lock = threading.Lock()
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("a", encoding="utf-8") as stream:
            with ThreadPoolExecutor(max_workers=args.workers) as ex:
                for res in (fut.result() for fut in as_completed([ex.submit(run_one, r) for r in todo])):
                    with lock:
                        if res["status"] == "ok":
                            existing[res["id"]] = res
                        stream.write(json.dumps(res, ensure_ascii=False) + "\n")
                        stream.flush()
    ok_n = sum(1 for r in rows if existing.get(r["id"], {}).get("status") == "ok")
    print(f"translate-prior finished: {ok_n}/{len(rows)} ok -> {args.output}")
    return 0 if ok_n == len(rows) else 1


def cmd_translate_graph(args: argparse.Namespace) -> int:
    dataset_root, rows = _load_dataset_rows(args.dataset, args.limit)
    model = args.model or read_setting_from_env("OPENAI_MODEL", "gpt-6.2-sol", args.env_file)
    effort = _parse_effort(args.reasoning_effort or read_setting_from_env("OPENAI_REASONING_EFFORT", "low", args.env_file))

    graph_dir = REPO_ROOT / "graph_agent"
    if str(graph_dir) not in sys.path:
        sys.path.insert(0, str(graph_dir))
    from build import FunctionCache, build, translation_input  # noqa: E402
    from common import read as read_json_file, save as save_json_file  # noqa: E402
    from models import LLMConfig, Sol, messages  # noqa: E402

    existing = {}
    if not args.dry_run:
        existing = {rec["id"]: rec for rec in load_jsonl_resilient(args.output) if rec.get("status") == "ok"}

    todo = [r for r in rows if r["id"] not in existing]
    print(f"translate-graph (offline snapshots): {len(todo)} todo (cached={len(existing)}) model={model} api_mode={args.api_mode}", flush=True)

    if args.dry_run:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("w", encoding="utf-8") as stream:
            for r in todo:
                hist_path = dataset_root / r["item_dir"] / "graph_agent" / "history.json"
                hist = read_json_file(hist_path)
                stream.write(json.dumps({
                    "id": r["id"],
                    "site": r["site"],
                    "source": r["source"],
                    "status": "dry_run",
                    "history": str(hist_path),
                    "steps": len(hist.get("steps", [])),
                }, ensure_ascii=False) + "\n")
        print(f"Dry-run verified {len(todo)} offline graph histories -> {args.output}")
        return 0

    api_key, _ = resolve_openai_api_key(args.env_file)
    prev_env_key = os.environ.get("OPENAI_API_KEY")
    os.environ["OPENAI_API_KEY"] = api_key
    cfg = LLMConfig(
        provider="openai",
        model=model,
        base_url="https://api.openai.com/v1",
        api_key_env="OPENAI_API_KEY",
        api_mode="chat_completions" if args.api_mode == "chat" else "responses",
        reasoning_effort=effort,
        timeout=args.timeout,
        min_request_interval=0.0,
    )

    def run_one(r: dict) -> dict:
        archive = dataset_root / r["item_dir"] / "graph_agent"
        out_dir = args.runs_dir / r["id"]
        out_dir.mkdir(parents=True, exist_ok=True)
        t0 = monotonic()
        client = Sol(out_dir, config=cfg)
        cache = FunctionCache(":memory:")
        try:
            history = read_json_file(archive / "history.json")
            def html(ref):
                return (archive / "snapshots" / f"{ref}.view.html").read_text(encoding="utf-8")
            graph = build(history, html, client.ask, cache, model=model)
            save_json_file(out_dir / "graph.json", graph)
            data = translation_input(history, graph)
            save_json_file(out_dir / "translation-input.json", messages("Translate", data))
            ko = client.ask("Translate", data)
            save_json_file(out_dir / "translation.json", {"source": r["source"], "korean": ko, "model": model})
            return {
                "id": r["id"],
                "site": r["site"],
                "source": r["source"],
                "status": "ok",
                "translation": ko,
                "model": model,
                "seconds": round(monotonic() - t0, 3),
            }
        except Exception as exc:  # noqa: BLE001
            return {"id": r["id"], "site": r["site"], "source": r["source"], "status": "api_error", "error": str(exc)[:300], "seconds": round(monotonic() - t0, 3)}
        finally:
            cache.db.close()

    try:
        if todo:
            lock = threading.Lock()
            args.output.parent.mkdir(parents=True, exist_ok=True)
            with args.output.open("a", encoding="utf-8") as stream:
                with ThreadPoolExecutor(max_workers=args.workers) as ex:
                    for res in (fut.result() for fut in as_completed([ex.submit(run_one, r) for r in todo])):
                        with lock:
                            if res["status"] == "ok":
                                existing[res["id"]] = res
                            stream.write(json.dumps(res, ensure_ascii=False) + "\n")
                            stream.flush()
    finally:
        if prev_env_key is None:
            os.environ.pop("OPENAI_API_KEY", None)
        else:
            os.environ["OPENAI_API_KEY"] = prev_env_key

    ok_n = sum(1 for r in rows if existing.get(r["id"], {}).get("status") == "ok")
    print(f"translate-graph finished: {ok_n}/{len(rows)} ok -> {args.output}")
    return 0 if ok_n == len(rows) else 1


def _add_common_api_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    p.add_argument("--env-file", type=Path, help="Explicit .env file containing OPENAI_API_KEY")
    p.add_argument("--model", help="OpenAI model id (default OPENAI_MODEL or gpt-6.2-sol)")
    p.add_argument("--reasoning-effort", help="Reasoning effort: low | medium | high | none (default low)")
    p.add_argument("--api-mode", choices=("responses", "chat"), default="responses")
    p.add_argument("--workers", type=int, default=8)
    p.add_argument("--timeout", type=int, default=120)
    p.add_argument("--limit", type=int, help="Evaluate only the first N items")
    p.add_argument("--dry-run", action="store_true", help="Write prompts/inputs without calling OpenAI API")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_ctx = sub.add_parser("export-contexts", help="Export objective Before/After DOM contexts JSONL")
    p_ctx.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    p_ctx.add_argument("--pre-window", type=int, default=512)
    p_ctx.add_argument("--mode", choices=("conditional", "dom", "static"), default="conditional")
    p_ctx.add_argument("--s1-max-chars", type=int, default=32000)
    p_ctx.add_argument("--limit", type=int)
    p_ctx.add_argument("--output", type=Path, default=REPO_ROOT / "evaluation" / "outputs" / "dom_contexts.jsonl")
    p_ctx.set_defaults(func=cmd_export_contexts)

    p_judge = sub.add_parser("judge", help="Blind 1-5 evaluation via OpenAI API")
    _add_common_api_args(p_judge)
    p_judge.add_argument("--mode", choices=("conditional", "dom", "static"), default="conditional")
    p_judge.add_argument("--pre-window", type=int, default=512)
    p_judge.add_argument("--s1-max-chars", type=int, default=32000)
    p_judge.add_argument("--prior-predictions", type=Path, help="Optional JSONL overriding prior_work translations")
    p_judge.add_argument("--graph-predictions", type=Path, help="Optional JSONL overriding graph_agent translations")
    p_judge.add_argument("--output", type=Path)
    p_judge.add_argument("--summary", type=Path)
    p_judge.set_defaults(func=cmd_judge)

    p_prior = sub.add_parser("translate-prior", help="Run prior_work (±128 HTML Q&A) via OpenAI API")
    _add_common_api_args(p_prior)
    p_prior.add_argument("--output", type=Path, default=REPO_ROOT / "evaluation" / "outputs" / "prior_predictions.jsonl")
    p_prior.set_defaults(func=cmd_translate_prior)

    p_graph = sub.add_parser("translate-graph", help="Re-run graph_agent offline on saved snapshots via OpenAI API")
    _add_common_api_args(p_graph)
    p_graph.add_argument("--output", type=Path, default=REPO_ROOT / "evaluation" / "outputs" / "graph_predictions.jsonl")
    p_graph.add_argument("--runs-dir", type=Path, default=REPO_ROOT / "evaluation" / "outputs" / "graph_runs")
    p_graph.set_defaults(func=cmd_translate_graph)

    args = parser.parse_args(argv)
    if args.command == "judge":
        out = REPO_ROOT / "evaluation" / "outputs"
        prefix = f"{args.mode}_judge"
        args.output = args.output or out / f"{prefix}_{'prompts' if args.dry_run else 'results'}.jsonl"
        args.summary = args.summary or out / f"{prefix}_summary.json"
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
