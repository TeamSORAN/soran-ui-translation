"""Evaluate preserved_dom_graph (codex/preserved-dom-graph) and compact_graph_edge_conditioned on 200 items."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from contextlib import closing
from hashlib import sha256
from html import escape
import json
from pathlib import Path
import sqlite3
from statistics import mean

from bs4 import BeautifulSoup, Comment, Tag

from evaluation import context_control as control
from evaluation import pipeline as p
from evaluation.context_plus_structural_graph import _batch_usage_meta, _norm
from evaluation.dom_context import _conditional_click, build_observed_changes, clip_postclick_view
from evaluation.eval_200_pure_context import (
    CACHE as PURE_CACHE,
    DATASETS,
    archived_verified_ratings,
    build_clean_graphs,
    load_archived_judge_context_only,
)
from evaluation.fresh_translation import paper, paper_sample
from evaluation.openai_batch import BatchQueue, MAX_REQUESTS
from evaluation.openai_client import resolve_openai_api_key
from models import SYSTEM, TRANSLATE_INSTRUCTION

NEW_METHODS = ("preserved_dom_graph", "compact_graph_edge_conditioned")
ALL_METHODS = ("source_only", "html_qa", "graph_agent", "judge_context_only", *NEW_METHODS)
CACHE = control.RUNS / "combined-200-preserved-and-compact"
OUT = p.HERE / "results" / "combined-200-preserved-and-compact"

LAYOUT = {"html", "body", "div", "span", "b", "i", "em", "strong", "small", "font"}
ATTRIBUTES = {
    "href", "alt", "title", "placeholder", "type", "name", "value", "role", "for",
    "checked", "selected", "disabled", "open", "multiple", "readonly", "required",
    "scope", "colspan", "rowspan", "datetime", "lang",
}

INLINE_LINK_INSTRUCTION = (
    "영어 원문에 해당하는 자연스러운 한국어 문구 하나만 출력하세요. "
    "이 요소는 독립 메뉴·버튼이 아니라 enclosing_sentence 문장 안에 삽입된 인라인 링크이므로, "
    "문장 흐름에 자연스럽게 이어지는 품사와 표현을 유지하고 도착 페이지 기능을 설명하는 독립 메뉴명처럼 바꾸지 마세요."
)

IN_PAGE_CONTROL_INSTRUCTION = (
    "영어 원문에 해당하는 자연스럽고 간결한 한국어 웹 UI 문구 하나만 출력하세요. "
    "같은 페이지 내에서 필터·옵션·탭 상태를 전환하는 컨트롤이므로, "
    "parallel_sibling_labels와 품사·간결성을 맞추고 상위 그룹 제목(governing_heading)의 명사를 중복 덧붙이지 마세요."
)

STATIC_OR_BLOCKED_INSTRUCTION = (
    "영어 원문에 해당하는 자연스럽고 간결한 한국어 웹 UI 문구 하나만 출력하세요. "
    "클릭 후 유효한 도착 화면이 없으므로(보안 검증 차단 또는 변화 없음), "
    "클릭 전 attributes(href 등)·governing_heading·parallel_sibling_labels·주변 HTML만 근거로 번역하세요."
)

ROUTE_NAV_INSTRUCTION = (
    "영어 원문에 해당하는 자연스럽고 간결한 한국어 웹 UI 문구 하나만 출력하세요. "
    "제공된 클릭 전 UI 위계·형제 라벨과 클릭 후 도착 화면 구조(title_after, 헤딩, 표·컨트롤, 도입부)를 근거로 "
    "다의어·약어·관용구를 정확히 해소하되, 원문이 이미 명확한 표준 용어·단독 명칭일 때는 "
    "불필요한 수식어·브랜드명·‘안내/목록’ 같은 어미를 억지로 덧붙이지 마세요."
)


def semantic_html(fragment: str) -> str:
    """Port of origin/codex/preserved-dom-graph:graph_agent/preserved_dom/graph.py."""
    soup = BeautifulSoup(fragment, "html.parser")
    for node in soup.find_all({"script", "style", "template", "noscript"}):
        node.decompose()
    for comment in soup.find_all(string=lambda s: isinstance(s, Comment)):
        comment.extract()

    def render(node):
        if not isinstance(node, Tag):
            return escape(" ".join(str(node).split()), quote=False)

        children = " ".join(part for child in node.children if (part := render(child)))
        attrs = []
        for key, value in node.attrs.items():
            if key in ATTRIBUTES or key.startswith("aria-"):
                value = " ".join(value) if isinstance(value, list) else str(value)
                attrs.append(f' {key}="{escape(value, quote=True)}"' if value else f" {key}")
        if node.name in LAYOUT and not attrs:
            return children
        opening = f"<{node.name}{''.join(attrs)}"
        return f"{opening}>{children}</{node.name}>" if children else f"{opening}/>"

    return " ".join(part for node in soup.children if (part := render(node)))


def build_preserved_dom_payload(capture_dir: Path, row: dict, step: dict | None) -> dict:
    history = p.read(capture_dir / "history.json")
    sample = paper_sample(capture_dir, history)
    preclick_512 = paper.fragment(sample, 512)
    target = history["target"]

    if step is not None:
        changes = build_observed_changes(history, row, step)
        post_path = capture_dir / "snapshots" / f"{step['after']}.view.html"
        post_view, _ = clip_postclick_view(post_path)
        graph = {
            "site": target["site"],
            "category": row["category"],
            "nodes": {
                "before": {
                    "url": changes["url_before"],
                    "title": changes["title_before"],
                    "target_marked_html": preclick_512,
                },
                "target": {
                    "text": target["source"],
                    "role": changes["target_role"],
                    "scope": changes["target_scope"],
                },
                "after": {
                    "url": changes["url_after"],
                    "title": changes["title_after"],
                    "semantic_html": semantic_html(post_view),
                },
            },
            "edges": [
                {"source": "before", "relation": "contains", "to": "target"},
                {
                    "source": "target",
                    "relation": "click",
                    "to": "after",
                    "changes": {k: v for k, v in changes.items() if k.endswith("_facts")},
                },
            ],
        }
    else:
        loc = history["location"]
        before_ref = loc["snapshot"]
        s0_meta = (history.get("snapshots") or {}).get(before_ref) or {}
        graph = {
            "site": target["site"],
            "category": row["category"],
            "nodes": {
                "before": {
                    "url": s0_meta.get("url", row["url"]),
                    "title": s0_meta.get("title", ""),
                    "target_marked_html": preclick_512,
                },
                "target": {
                    "text": target["source"],
                    "role": loc.get("role", row.get("role")),
                    "scope": loc.get("scope"),
                },
            },
            "edges": [
                {"source": "before", "relation": "contains", "to": "target"},
            ],
        }
    return {"english_source": target["source"], "observed_graph": graph}


def extract_table_headers(s1_view_html: str) -> list[str]:
    soup = BeautifulSoup(s1_view_html, "html.parser")
    headers = []
    for el in soup.find_all(["th", "caption"]):
        if el.find_parent(["footer", "nav", "header"]):
            continue
        txt = _norm(el.get_text(" "))
        if 1 < len(txt) <= 80 and txt not in headers:
            headers.append(txt)
        if len(headers) >= 10:
            break
    return headers


def select_edge_instruction(meta: dict) -> str:
    if meta["ui_placement"] == "inline_link_in_sentence":
        return INLINE_LINK_INSTRUCTION
    edge = meta["transition_edge_type"]
    if edge in ("in_page_filter_or_anchor_change", "in_page_ui_state_change"):
        return IN_PAGE_CONTROL_INSTRUCTION
    if edge in ("blocked_by_security_verification", "static_or_no_visible_change"):
        return STATIC_OR_BLOCKED_INSTRUCTION
    return ROUTE_NAV_INSTRUCTION


def prepare():
    baseline = defaultdict(dict)
    for r in control.records(control.BASE / "scores.csv"):
        if r["dataset"] not in DATASETS:
            continue
        item_key = (r["dataset"], r["id"])
        if r["method"] in baseline[item_key]:
            raise ValueError(f"Duplicate baseline: {item_key}, {r['method']}")
        baseline[item_key][r["method"]] = r

    targets = [r for r in p.load_targets() if r["dataset"] in DATASETS]
    if set(baseline) != {(r["dataset"], r["id"]) for r in targets}:
        raise ValueError("Target IDs differ from the archived 200-item experiment")

    ctx_rows, ctx_avg_tokens = load_archived_judge_context_only()
    templates = {}
    prompts = {m: {} for m in NEW_METHODS}
    metas = {}

    for row in targets:
        dataset, key = row["dataset"], row["id"]
        item_key = (dataset, key)
        group = baseline[item_key]
        if set(group) != set(p.METHODS):
            raise ValueError(f"{item_key}: incomplete baseline")

        capture = group["graph_agent"]["capture_source"]
        folder = {"live": "ui-200", "dataset_snapshot": "ui-200-snapshot-supplement"}[capture]
        item_dir = control.RUNS / folder / p.DATASETS[dataset] / key
        mode, judge = p.judge_context(item_dir, row)
        template = judge("__CANDIDATE__")[0]["content"]
        for r in group.values():
            messages = [dict(role="user", content=template.replace("__CANDIDATE__", r["translation"]))]
            if (
                r["source"] != row["source"]
                or r["context_mode"] != mode
                or r["capture_source"] != capture
                or r["requested_judge"] != p.JUDGE
                or control.judge_fingerprint(r["candidate"], messages) != r["fingerprint"]
            ):
                raise ValueError(f"{item_key}: reconstructed prompt differs from the scored baseline")
        templates[item_key] = template

        ctx_info = dict(ctx_rows[item_key])
        if "fingerprint" not in ctx_info:
            cand = f"{dataset}/{key}/" + sha256(ctx_info["translation"].encode()).hexdigest()
            msgs = [dict(role="user", content=template.replace("__CANDIDATE__", ctx_info["translation"]))]
            ctx_info["fingerprint"] = control.judge_fingerprint(cand, msgs)
            ctx_info["returned_judge"] = p.JUDGE
        group["judge_context_only"] = ctx_info

        capture_dir = item_dir / "capture"
        history = p.read(capture_dir / "history.json")
        step = _conditional_click(history, row)

        preserved_payload = build_preserved_dom_payload(capture_dir, row, step)
        prompts["preserved_dom_graph"][item_key] = [
            {"role": "system", "content": SYSTEM + TRANSLATE_INSTRUCTION},
            {"role": "user", "content": json.dumps(preserved_payload, ensure_ascii=False, separators=(",", ":"))},
        ]

        _, compact_payload, meta = build_clean_graphs(capture_dir, row)
        if compact_payload["postclick_structural_node"] is not None and step is not None:
            s1_view = (capture_dir / "snapshots" / f"{step['after']}.view.html").read_text(encoding="utf-8", errors="replace")
            th_texts = extract_table_headers(s1_view)
            if th_texts:
                compact_payload["postclick_structural_node"]["table_headers"] = th_texts

        metas[item_key] = meta
        prompts["compact_graph_edge_conditioned"][item_key] = [
            {"role": "system", "content": SYSTEM + select_edge_instruction(meta)},
            {"role": "user", "content": json.dumps(compact_payload, ensure_ascii=False, indent=2)},
        ]

    return baseline, templates, prompts, metas, ctx_avg_tokens


def translate_all_batch(
    prompts: dict[str, dict[tuple[str, str], list[dict[str, str]]]],
    baseline: dict,
    cache: Path = CACHE,
    batch_size: int = MAX_REQUESTS,
) -> dict[str, dict[tuple[str, str], dict]]:
    cache.mkdir(parents=True, exist_ok=True)
    translations = {m: {} for m in NEW_METHODS}
    remaining = []

    for method in NEW_METHODS:
        for item_key in sorted(prompts[method]):
            dataset, key = item_key
            mdir = cache / method / p.DATASETS[dataset]
            mdir.mkdir(parents=True, exist_ok=True)
            msgs = prompts[method][item_key]
            digest = sha256(json.dumps([p.MODEL, p.EFFORT, msgs], ensure_ascii=False).encode()).hexdigest()
            path = mdir / f"{key}.json"
            if path.exists():
                cached = p.read(path)
                if cached["prompt_sha256"] == digest:
                    translations[method][item_key] = cached
                    continue
            remaining.append((method, item_key, msgs, digest, path))

    if not remaining:
        return translations

    from openai import OpenAI

    api_key, _ = resolve_openai_api_key()
    with (
        OpenAI(api_key=api_key, base_url="https://api.openai.com/v1", timeout=120) as client,
        closing(sqlite3.connect(cache / "openai-batch.sqlite")) as db,
    ):
        queue = BatchQueue(db, client, batch_size=batch_size)
        queue.retry_errors()
        queue.resume()

        pending_items = []
        for method, item_key, msgs, digest, path in remaining:
            dataset, key = item_key
            item_name = f"{p.DATASETS[dataset]}/{key}"
            body = dict(model=p.MODEL, reasoning={"effort": p.EFFORT}, input=msgs, store=False)
            req_id = sha256(json.dumps([item_name, method, body], sort_keys=True, ensure_ascii=False).encode()).hexdigest()
            answer = queue.request(item_name, method, msgs)
            pending_items.append([method, item_key, item_name, msgs, digest, path, req_id, answer])

        if queue.pending:
            print(f"OpenAI Batch: submitting {len(queue.pending)} requests across {len(NEW_METHODS)} methods", flush=True)
            queue.flush()
            for entry in pending_items:
                if entry[7] is None:
                    entry[7] = queue.request(entry[2], entry[0], entry[3])

        for method, item_key, item_name, _, digest, path, req_id, answer in pending_items:
            if answer is None:
                raise RuntimeError(f"{method}/{item_key}: batch completed without answer")
            text = answer.strip()
            source = baseline[item_key]["source_only"]["source"]
            if text.lower() != source.lower() and not any("가" <= char <= "힣" for char in text):
                queue.reject(item_name, method, f"invalid Korean translation {text!r}")
                raise ValueError(f"{method}/{item_key}: invalid Korean translation {text!r}")
            model, response_id, usage = _batch_usage_meta(db, req_id)
            result = dict(
                dataset=item_key[0],
                id=item_key[1],
                method=method,
                translation=text,
                prompt_sha256=digest,
                model=model,
                response_id=response_id,
                usage=usage,
            )
            p.save(path, result)
            translations[method][item_key] = result
    return translations


def load_all_verified_ratings() -> dict[str, tuple[int, str, str]]:
    ratings = archived_verified_ratings()
    pure_db = PURE_CACHE / "ratings.sqlite"
    if pure_db.exists():
        with closing(sqlite3.connect(pure_db.as_uri() + "?mode=ro", uri=True)) as db:
            for fp, sc, model, raw in db.execute(
                "SELECT fingerprint, score, returned_model, raw FROM ratings WHERE returned_model=?",
                (p.JUDGE,),
            ):
                ratings[fp] = (int(sc), model, raw)
    return ratings


def score_all(baseline: dict, templates: dict, translations: dict[str, dict[tuple[str, str], dict]]):
    archived = load_all_verified_ratings()
    pending = {}
    records_new = {m: {} for m in NEW_METHODS}
    reused_baseline = 0
    reused_archived = 0

    for method in NEW_METHODS:
        for item_key in sorted(baseline):
            dataset, key = item_key
            text = translations[method][item_key]["translation"]
            candidate = f"{dataset}/{key}/" + sha256(text.encode()).hexdigest()
            matched = next(
                (r for m, r in baseline[item_key].items() if m in (*p.METHODS, "judge_context_only") and r["translation"] == text),
                None,
            )
            judge_msgs = [dict(role="user", content=templates[item_key].replace("__CANDIDATE__", text))]
            fp = control.judge_fingerprint(candidate, judge_msgs)
            if matched:
                reused_baseline += 1
                records_new[method][item_key] = dict(
                    translation=text,
                    score=int(matched["score"]),
                    returned_judge=matched["returned_judge"],
                    fingerprint=matched["fingerprint"],
                    score_origin="shared_baseline",
                )
            elif fp in archived:
                reused_archived += 1
                sc, model, _ = archived[fp]
                records_new[method][item_key] = dict(
                    translation=text,
                    score=int(sc),
                    returned_judge=model,
                    fingerprint=fp,
                    score_origin="archived_sqlite",
                )
            else:
                if candidate not in pending:
                    pending[candidate] = judge_msgs
                records_new[method][item_key] = dict(
                    translation=text,
                    candidate=candidate,
                    score_origin="new_judge",
                )

    total_slots = len(baseline) * len(NEW_METHODS)
    print(
        f"Judge: {len(pending)} unique new candidates to score "
        f"(reused baseline={reused_baseline}, archived_sqlite={reused_archived}, "
        f"cross-method dedup={total_slots - reused_baseline - reused_archived - len(pending)})",
        flush=True,
    )
    with closing(sqlite3.connect(CACHE / "ratings.sqlite")) as db:
        p.init_ratings(db)
        ratings = (
            p.score_candidates(
                db, "baze/" + p.JUDGE, p.JUDGE_SETTINGS, pending,
                workers=4, interval=0.55, per_candidate_cache=True,
            )
            if pending
            else {}
        )

    for method in NEW_METHODS:
        for item_key, rec in records_new[method].items():
            if "candidate" in rec:
                val, model, _, fp = ratings[rec["candidate"]]
                rec.update(score=int(val), returned_judge=model, fingerprint=fp)
            baseline[item_key][method] = rec


def report(
    baseline: dict,
    metas: dict,
    translations: dict[str, dict[tuple[str, str], dict]],
    ctx_avg_tokens: dict[str, float],
):
    token_totals = {
        (r["dataset"], r["method"]): int(r["total_tokens"])
        for r in control.records(control.BASE / "tokens-by-method.csv")
        if r["dataset"] in DATASETS
    }

    rows = []
    for item_key in sorted(baseline):
        dataset, key = item_key
        group = baseline[item_key]
        ctx_sc = int(group["judge_context_only"]["score"])
        g_sc = int(group["graph_agent"]["score"])
        pd_sc = int(group["preserved_dom_graph"]["score"])
        ce_sc = int(group["compact_graph_edge_conditioned"]["score"])
        row = dict(
            dataset=dataset,
            id=key,
            source=group["source_only"]["source"],
            context_mode=group["graph_agent"]["context_mode"],
            capture_source=group["graph_agent"]["capture_source"],
            ui_placement=metas[item_key]["ui_placement"],
            transition_edge_type=metas[item_key]["transition_edge_type"],
            source_vs_destination_relation=metas[item_key]["source_vs_destination_relation"],
        )
        for m in ALL_METHODS:
            row[f"{m}_translation"] = group[m]["translation"]
            row[f"{m}_score"] = int(group[m]["score"])
        for m in NEW_METHODS:
            row[f"{m}_origin"] = group[m]["score_origin"]
            row[f"{m}_tokens"] = translations[m][item_key]["usage"]["total_tokens"]
        row["preserved_delta_vs_ctx"] = pd_sc - ctx_sc
        row["compact_edge_delta_vs_ctx"] = ce_sc - ctx_sc
        row["preserved_delta_vs_graph"] = pd_sc - g_sc
        row["compact_edge_delta_vs_graph"] = ce_sc - g_sc
        rows.append(row)

    OUT.mkdir(parents=True, exist_ok=True)
    p.write_csv(OUT / "paired.csv", rows[0].keys(), rows)

    def wtl(diffs):
        return dict(improved=sum(d > 0 for d in diffs), tied=diffs.count(0), declined=sum(d < 0 for d in diffs))

    summary = {}
    for split in (*DATASETS, "combined"):
        subset = [r for r in rows if split == "combined" or r["dataset"] == split]
        n = len(subset)
        methods_info = {}
        for m in ALL_METHODS:
            scores = [r[f"{m}_score"] for r in subset]
            if m in p.METHODS:
                ds_list = DATASETS if split == "combined" else (split,)
                avg_tok = sum(token_totals[(d, m)] for d in ds_list) / n
            elif m == "judge_context_only":
                ds_list = DATASETS if split == "combined" else (split,)
                avg_tok = sum(ctx_avg_tokens[d] * 100.0 for d in ds_list) / n
            else:
                avg_tok = sum(r[f"{m}_tokens"] for r in subset) / n
            methods_info[m] = dict(
                mean=mean(scores),
                distribution=dict(sorted(Counter(scores).items())),
                avg_tokens_per_item=round(avg_tok, 2),
            )
        summary[split] = dict(
            n=n,
            methods=methods_info,
            comparisons=dict(
                preserved_vs_judge_context_only=wtl([r["preserved_delta_vs_ctx"] for r in subset]),
                compact_edge_vs_judge_context_only=wtl([r["compact_edge_delta_vs_ctx"] for r in subset]),
                preserved_vs_graph_agent=wtl([r["preserved_delta_vs_graph"] for r in subset]),
                compact_edge_vs_graph_agent=wtl([r["compact_edge_delta_vs_graph"] for r in subset]),
                preserved_vs_compact_edge=wtl([r["preserved_dom_graph_score"] - r["compact_graph_edge_conditioned_score"] for r in subset]),
            ),
        )

    p.save(OUT / "summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Verify 200 captures, 600 fingerprints, and 400 prompts offline")
    parser.add_argument(
        "--batch-size",
        type=int,
        default=MAX_REQUESTS,
        help=f"Maximum OpenAI requests per batch file (1..{MAX_REQUESTS})",
    )
    args = parser.parse_args()
    if not 1 <= args.batch_size <= MAX_REQUESTS:
        parser.error(f"--batch-size must be between 1 and {MAX_REQUESTS}")

    baseline, templates, prompts, metas, ctx_avg_tokens = prepare()
    print(
        f"Verified {len(baseline)} captures, {len(baseline)*3} archived judge fingerprints, "
        f"and {sum(len(v) for v in prompts.values())} new prompts.",
        flush=True,
    )
    if args.check:
        return

    translations = translate_all_batch(prompts, baseline, cache=CACHE, batch_size=args.batch_size)
    score_all(baseline, templates, translations)
    report(baseline, metas, translations, ctx_avg_tokens)


if __name__ == "__main__":
    main()
