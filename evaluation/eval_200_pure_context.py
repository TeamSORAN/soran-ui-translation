"""Evaluate pure structural UI context (with exact 1-line TRANSLATE_INSTRUCTION) across all 200 items."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
from statistics import mean

from bs4 import BeautifulSoup, NavigableString, Tag

from evaluation import context_control as control
from evaluation import pipeline as p
from evaluation.context_plus_structural_graph import (
    _batch_usage_meta,
    _control_label,
    _norm,
    classify_transition_edge,
    extract_postclick_outline,
    extract_preclick_hierarchy,
)
from evaluation.dom_context import _conditional_click, build_observed_changes
from evaluation.fresh_translation import paper, paper_sample
from evaluation.openai_batch import BatchQueue, MAX_REQUESTS
from evaluation.openai_client import resolve_openai_api_key
from models import SYSTEM, TRANSLATE_INSTRUCTION

DATASETS = ("interactive-graph-eval-100", "interactive-graph-ui-100-20261203")
NEW_METHODS = ("prepended_clean_graph", "compact_clean_graph")
ALL_METHODS = ("source_only", "html_qa", "graph_agent", "judge_context_only", *NEW_METHODS)
CACHE = control.RUNS / "combined-200-pure-context"
OUT = p.HERE / "results" / "combined-200-pure-context"


def extract_tight_siblings(target_el: Tag) -> list[str]:
    """Prefer immediate tight list/group (2-25 interactive children) before falling back to section/footer."""
    candidates_containers = []
    li_parent = target_el.find_parent("li")
    if li_parent and isinstance(li_parent.parent, Tag):
        candidates_containers.append(li_parent.parent)
    if isinstance(target_el.parent, Tag):
        candidates_containers.append(target_el.parent)
    for tag_name in ("ul", "ol", "fieldset", "nav", "tr"):
        p_el = target_el.find_parent(tag_name)
        if p_el is not None:
            candidates_containers.append(p_el)

    chosen = None
    for cont in candidates_containers:
        if cont.name == "body":
            continue
        elems = cont.find_all(attrs={"data-element": True})
        if 2 <= len(elems) <= 25:
            chosen = cont
            break
        if chosen is None and len(elems) >= 2:
            chosen = cont

    if chosen is None:
        chosen = (
            target_el.find_parent(["ul", "ol", "fieldset", "nav", "tr"])
            or target_el.find_parent(["section", "article", "footer", "header", "aside"])
            or target_el.parent
        )
    if not isinstance(chosen, Tag):
        return []

    sibs, seen = [], set()
    for child in chosen.find_all(attrs={"data-element": True}):
        lbl = _control_label(child)
        if not lbl or len(lbl) > 80:
            continue
        mark = f"[TARGET] {lbl}" if child is target_el else lbl
        if mark not in seen:
            seen.add(mark)
            sibs.append(mark)
    if len(sibs) > 15:
        t_idx = next((i for i, s in enumerate(sibs) if s.startswith("[TARGET]")), 0)
        start = max(0, t_idx - 7)
        sibs = sibs[start:min(len(sibs), start + 15)]
    return sibs


def _content_tokens(text: str) -> list[str]:
    stop = {"the", "a", "an", "of", "for", "and", "or", "in", "on", "to", "with", "at", "by", "from"}
    toks = re.findall(r"[a-z0-9]+", (text or "").lower())
    return [t for t in toks if t not in stop]


def compute_source_vs_destination_relation(source: str, post_outline: dict | None) -> str:
    if post_outline is None:
        return "no_destination_change"
    src_low = _norm(source).lower()
    h1s = [_norm(h).rstrip("¶").strip().lower() for h in (post_outline.get("primary_headings_h1") or [])]
    title_after = _norm(post_outline.get("title_after") or "").lower()
    title_head = re.split(r"\s*[|\-–—:]\s*", title_after)[0].strip() if title_after else ""

    if src_low in h1s or (title_head and src_low == title_head):
        return "exact_heading_match"

    src_toks = _content_tokens(source)
    if not src_toks:
        return "destination_heading_paraphrased_or_redirected"

    for cand in [*h1s, title_after]:
        cand_toks = set(_content_tokens(cand))
        if not cand_toks:
            continue
        matched = all(any(ct.startswith(st[:5]) or st.startswith(ct[:5]) for ct in cand_toks) for st in src_toks)
        if matched:
            if len(cand_toks) <= len(src_toks) and len(src_toks) >= 2:
                return "exact_heading_match"
            return "expanded_in_destination_heading"
    return "destination_heading_paraphrased_or_redirected"


def prepend_graph_header(orig_user: str, header: dict) -> str:
    marker = "\n\n== Fragment of a webpage"
    head_part, sep, dom_part = orig_user.partition(marker)
    if not sep:
        raise ValueError("Expected webpage fragment marker in control prompt")
    return (
        head_part
        + "\n\n== UI Interaction Graph Structure (Role, Hierarchy & Sibling Controls) ==\n"
        + json.dumps(header, ensure_ascii=False, indent=2)
        + sep
        + dom_part
    )


def detect_ui_placement(target_el: Tag | None, source: str) -> tuple[str, str | None]:
    """Distinguish inline prose links from standalone UI controls."""
    if target_el is None or target_el.name != "a" or target_el.find_parent("nav") is not None:
        return "standalone_ui_control", None
    parent = target_el.parent
    if not isinstance(parent, Tag):
        return "standalone_ui_control", None
    if parent.name not in ("p", "td", "blockquote", "dd", "figcaption", "li", "span", "div"):
        return "standalone_ui_control", None

    if parent.name == "li" and isinstance(parent.parent, Tag):
        lis = parent.parent.find_all("li", recursive=False)
        if lis:
            link_only = sum(
                1 for li in lis
                if (a := li.find("a")) is not None and _norm(li.get_text(" ")) == _norm(a.get_text(" "))
            )
            if link_only > len(lis) / 2:
                return "standalone_ui_control", None

    direct_prose = _norm(" ".join(str(t) for t in parent.children if isinstance(t, NavigableString)))
    parent_text = _norm(parent.get_text(" "))
    if len(direct_prose) >= 12 and len(parent_text) > len(source) + 15 and len(parent_text) <= 400:
        return "inline_link_in_sentence", parent_text[:240]
    return "standalone_ui_control", None


def extract_postclick_extras(s1_view_html: str) -> tuple[list[str], list[str]]:
    """Extract compact main controls and lead reference snippets from s1.view.html."""
    soup = BeautifulSoup(s1_view_html, "html.parser")
    main_region = soup.find("main") or soup.find("article") or soup.find("form") or soup
    controls = []
    for el in main_region.find_all(["input", "button", "select", "a"], limit=80):
        if el.name == "a" and el.find_parent(["footer", "nav", "header"]):
            continue
        lbl = _control_label(el)
        if lbl and 1 < len(lbl) <= 70:
            entry = f"{el.name}:{lbl}"
            if entry not in controls:
                controls.append(entry)
        if len(controls) >= 12:
            break

    prose = []
    content_root = soup.find("main") or soup.find("article") or soup.body or soup
    for el in content_root.find_all(["p", "li", "strong", "blockquote", "dd"]):
        if el.find_parent(["nav", "footer", "header", "dialog"]):
            continue
        txt = _norm(el.get_text(" "))
        if len(txt) >= 25 and txt not in prose:
            prose.append(txt[:220])
        if len(prose) >= 5:
            break
    return controls, prose


def build_clean_graphs(capture_dir: Path, row: dict) -> tuple[dict, dict, dict]:
    """Return (header_for_prepended, compact_payload, metadata_summary)."""
    history = p.read(capture_dir / "history.json")
    before = history["location"]["snapshot"]
    s0_view = (capture_dir / "snapshots" / f"{before}.view.html").read_text(encoding="utf-8", errors="replace")

    pre_base = extract_preclick_hierarchy(s0_view, history["location"], row["source"])
    soup = BeautifulSoup(s0_view, "html.parser")
    eid = history["location"].get("element_id", "")
    target_el = soup.find(attrs={"data-element": eid}) if eid else None
    if target_el is None:
        for el in soup.find_all(True):
            if _norm(el.get_text(" ")) == row["source"]:
                target_el = el
                break

    ui_placement, enclosing_sentence = detect_ui_placement(target_el, row["source"])
    pre_clean = {
        "url": history["snapshots"][before]["url"],
        "title": history["snapshots"][before]["title"],
        "ui_placement": ui_placement,
        **({"enclosing_sentence": enclosing_sentence} if enclosing_sentence else {}),
        "role": pre_base["role"],
        "scope": pre_base["scope"],
        "attributes": pre_base["attributes"],
        "ancestor_landmarks": pre_base["ancestor_landmarks"],
        "governing_heading": pre_base["governing_heading"],
    }
    if ui_placement != "inline_link_in_sentence":
        tight = extract_tight_siblings(target_el) if target_el is not None else []
        pre_clean["parallel_sibling_labels"] = tight or pre_base["parallel_sibling_labels"]

    step = _conditional_click(history, row)
    url_before = history["snapshots"][before]["url"]
    title_before = history["snapshots"][before]["title"]
    url_after = title_after = s1_view = None
    if step is not None:
        after = step["after"]
        url_after = history["snapshots"][after]["url"]
        title_after = history["snapshots"][after]["title"]
        s1_view = (capture_dir / "snapshots" / f"{after}.view.html").read_text(encoding="utf-8", errors="replace")

    edge_type, edge_note = classify_transition_edge(url_before, url_after, title_after, s1_view, step)
    post_outline = None
    post_compact = None
    if step is not None and edge_type != "blocked_by_security_verification":
        post_outline = extract_postclick_outline(s1_view or "", title_after or "")
        controls, prose = extract_postclick_extras(s1_view or "")
        post_compact = {
            **post_outline,
            "main_controls_sample": controls,
            "lead_reference_snippets": prose,
        }

    relation = compute_source_vs_destination_relation(row["source"], post_outline)

    prepended_header = {
        "preclick_ui_hierarchy": pre_clean,
        "transition_edge_type": edge_type,
        "source_vs_destination_relation": relation,
        **({"transition_note": edge_note} if edge_note else {}),
        "postclick_structural_outline": post_outline,
    }

    frag_256 = paper.fragment(paper_sample(capture_dir, history), 256)
    if step is None:
        transition_edge = {"type": edge_type, "source_vs_destination_relation": relation}
    elif edge_type == "blocked_by_security_verification":
        transition_edge = {
            "type": edge_type,
            "source_vs_destination_relation": relation,
            "intended_url_after": url_after,
            "note": edge_note,
        }
    else:
        obs = build_observed_changes(history, row, step)
        transition_edge = {
            "type": edge_type,
            "source_vs_destination_relation": relation,
            "url_before": url_before,
            "url_after": url_after,
            "title_before": title_before,
            "title_after": title_after,
            "within_scope_added": obs["within_scope_added_facts"][:10],
            "page_added_sample": obs["sample_page_added_facts"][:15],
        }

    compact_payload = {
        "english_source": row["source"],
        "site": row["site"],
        "domain_category": row["category"],
        "preclick_ui_hierarchy": {**pre_clean, "marked_html_256": frag_256},
        "transition_edge": transition_edge,
        "postclick_structural_node": post_compact,
    }
    meta = {
        "ui_placement": ui_placement,
        "transition_edge_type": edge_type,
        "source_vs_destination_relation": relation,
    }
    return prepended_header, compact_payload, meta


def load_archived_judge_context_only() -> tuple[dict[tuple[str, str], dict], dict[str, float]]:
    ctx_rows = {}
    for r in control.records(control.OUT / "scores.csv"):
        if r["method"] == control.METHOD:
            key = r["id"]
            cached = p.read(control.CACHE / f"{key}.json")
            ctx_rows[("interactive-graph-eval-100", key)] = dict(
                translation=r["translation"],
                score=int(r["score"]),
                returned_judge=r["returned_judge"],
                fingerprint=r["fingerprint"],
                tokens=cached["usage"]["total_tokens"],
            )
    ui_paired = p.HERE / "results" / "interactive-graph-ui-100-20261203" / "structural_graph_comparison" / "paired.csv"
    ui_cache = control.RUNS / "ui-100-structural-graph-comparison" / "judge_context_only"
    for r in control.records(ui_paired):
        key = r["id"]
        cached = p.read(ui_cache / f"{key}.json")
        # Recompute fingerprint cleanly later during prepare verification
        ctx_rows[("interactive-graph-ui-100-20261203", key)] = dict(
            translation=r["judge_context_only_translation"],
            score=int(r["judge_context_only_score"]),
            tokens=int(r["judge_context_only_tokens"]),
            prompt_sha256=cached["prompt_sha256"],
        )
    if len(ctx_rows) != 200:
        raise ValueError(f"Expected 200 judge_context_only rows, got {len(ctx_rows)}")

    eval_summary = {r["method"]: float(r["tokens_per_item"]) for r in control.records(control.OUT / "summary.csv")}
    ctx_avg_tokens = {
        "interactive-graph-eval-100": eval_summary["judge_context_only"],
        "interactive-graph-ui-100-20261203": sum(
            v["tokens"] for (ds, _), v in ctx_rows.items() if ds == "interactive-graph-ui-100-20261203"
        ) / 100.0,
    }
    return ctx_rows, ctx_avg_tokens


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

        ctx_msgs = control.translation_prompt(row, mode, template)
        prepended_header, compact_payload, meta = build_clean_graphs(item_dir / "capture", row)
        metas[item_key] = meta

        system_msg = {"role": "system", "content": SYSTEM + TRANSLATE_INSTRUCTION}
        prompts["prepended_clean_graph"][item_key] = [
            system_msg,
            {"role": "user", "content": prepend_graph_header(ctx_msgs[-1]["content"], prepended_header)},
        ]
        prompts["compact_clean_graph"][item_key] = [
            system_msg,
            {"role": "user", "content": json.dumps(compact_payload, ensure_ascii=False, indent=2)},
        ]
    return baseline, templates, prompts, metas, ctx_avg_tokens


def translate_all_batch(
    prompts: dict[str, dict[tuple[str, str], list[dict[str, str]]]],
    baseline: dict,
    cache: Path = CACHE,
    batch_size: int = MAX_REQUESTS,
) -> dict[str, dict[tuple[str, str], dict]]:
    """Queue and submit all uncached requests across 200 items x 2 methods in one OpenAI Batch."""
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


def archived_verified_ratings() -> dict[str, tuple[int, str, str]]:
    """Load verified qwen3.8-flash ratings from existing official runs."""
    ratings = {}
    folders = (
        "eval-100-context-plus-functions",
        "eval-100-context-split-functions",
        "eval-100-graph-without-html",
        "eval-100-graph-without-observations",
        "ui-100-structural-graph-comparison",
        "eval-100-context-control",
        "ui-200-snapshot-supplement",
        "ui-200",
    )
    for folder in folders:
        db_path = control.RUNS / folder / "ratings.sqlite"
        if not db_path.exists():
            continue
        with closing(sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)) as db:
            for fp, sc, model, raw in db.execute(
                "SELECT fingerprint, score, returned_model, raw FROM ratings WHERE returned_model=?",
                (p.JUDGE,),
            ):
                ratings[fp] = (int(sc), model, raw)
    return ratings


def score_all(baseline: dict, templates: dict, translations: dict[str, dict[tuple[str, str], dict]]):
    archived = archived_verified_ratings()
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
        p_sc = int(group["prepended_clean_graph"]["score"])
        c_sc = int(group["compact_clean_graph"]["score"])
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
        row["prepended_delta_vs_ctx"] = p_sc - ctx_sc
        row["compact_delta_vs_ctx"] = c_sc - ctx_sc
        row["prepended_delta_vs_graph"] = p_sc - g_sc
        row["compact_delta_vs_graph"] = c_sc - g_sc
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
                prepended_vs_judge_context_only=wtl([r["prepended_delta_vs_ctx"] for r in subset]),
                compact_vs_judge_context_only=wtl([r["compact_delta_vs_ctx"] for r in subset]),
                prepended_vs_graph_agent=wtl([r["prepended_delta_vs_graph"] for r in subset]),
                compact_vs_graph_agent=wtl([r["compact_delta_vs_graph"] for r in subset]),
                prepended_vs_compact=wtl([r["prepended_clean_graph_score"] - r["compact_clean_graph_score"] for r in subset]),
            ),
            ui_placement_counts=dict(Counter(r["ui_placement"] for r in subset)),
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
    placement_counts = Counter(m["ui_placement"] for m in metas.values())
    print(
        f"Verified {len(baseline)} captures, {len(baseline)*3} archived judge fingerprints, "
        f"and {sum(len(v) for v in prompts.values())} new prompts. "
        f"ui_placement={dict(placement_counts)}",
        flush=True,
    )
    if args.check:
        return

    translations = translate_all_batch(prompts, baseline, cache=CACHE, batch_size=args.batch_size)
    score_all(baseline, templates, translations)
    report(baseline, metas, translations, ctx_avg_tokens)


if __name__ == "__main__":
    main()
