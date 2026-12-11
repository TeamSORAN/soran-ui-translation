"""Compare judge_context_only, hierarchy_v2, and hierarchy_v3_clean_graph on interactive-graph-ui-100-20261203."""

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

from bs4 import BeautifulSoup, Tag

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
from evaluation.dom_context import _conditional_click
from evaluation.openai_batch import BatchQueue, MAX_REQUESTS
from evaluation.openai_client import resolve_openai_api_key
from models import SYSTEM

DATASET = "interactive-graph-ui-100-20261203"
SUBDIR = p.DATASETS[DATASET]
NEW_METHODS = ("judge_context_only", "hierarchy_v2", "hierarchy_v3_clean_graph")
ALL_METHODS = ("source_only", "html_qa", "graph_agent", *NEW_METHODS)
CACHE = control.RUNS / "ui-100-structural-graph-comparison"
OUT = p.HERE / "results" / DATASET / "structural_graph_comparison"

HIERARCHY_V2_INSTRUCTION = (
    "영어 원문에 해당하는 자연스럽고 간결한 한국어 웹 UI 문구 하나만 출력하세요.\n"
    "제공된 UI 상호작용 그래프(요소 역할, 상위 제목, 병렬 형제 라벨, 전이 유형, 도착 화면 구조)와 화면 근거를 다음 원칙에 따라 활용하세요:\n"
    "1. [위계 및 형제 병렬성]: 상위 그룹 제목(governing_heading) 아래의 체크박스·필터·탭 선택지는 병렬 형제 라벨(parallel_sibling_labels)과 형태·간결성을 맞추고, 상위 그룹 명사나 도착 화면 세부 주제를 불필요하게 중복 덧붙이지 마세요.\n"
    "2. [어휘 정밀성 및 본문 오염 방지]: 표준 한국어 대역어나 정착된 한글 외래어가 있는 전문·학술·기술 용어는 그 핵심 어휘를 유지하세요. 도착 화면 본문의 사전적 정의·코드 예시나 더 넓은 제목에 끌려 설명구로 풀어쓰거나 다른 일반어로 흐리지 마세요.\n"
    "3. [탐색 링크의 포괄 범위 및 한국어 UI 관용성]: 메뉴·푸터 링크는 클릭 후 도착 화면의 실제 섹션 구성을 폭넓게 포괄하는 자연스러운 한국어 웹 UI 명칭(정착된 한글 외래어 표기 포함)을 사용하되, 약어·고유 브랜드가 아닌 일반 영단어를 영문 알파벳 그대로 남기지 마세요. 클릭 후 보안 검증 화면이 뜬 경우에는 클릭 전 상위 제목·형제 분류·URL만 근거로 삼으세요."
)

HIERARCHY_V3_INSTRUCTION = (
    "영어 원문에 해당하는 자연스럽고 간결한 한국어 웹 UI 문구 하나만 출력하세요.\n"
    "제공된 UI 상호작용 그래프(요소 역할, 상위 제목, 병렬 형제 라벨, 전이 유형, 원문-도착지 관계, 도착 화면 구조)와 화면 근거를 다음 원칙에 따라 활용하세요:\n"
    "1. [위계 및 형제 병렬성]: 같은 페이지 내 체크박스·필터·정렬·공통 탭(transition_edge_type이 in_page_*이거나 짧은 병렬 메뉴 탭)은 병렬 형제 라벨(parallel_sibling_labels)과 형태·간결성을 맞추고 상위 그룹 제목(governing_heading) 명사나 도착 화면 세부 주제를 불필요하게 중복 덧붙이지 마세요. 반면 독립 문서·정책·안내·분류 페이지로 이동하는 링크(route_navigation)는 지나치게 단편적으로 축약하지 말고 도착지 구성을 자연스럽게 반영하세요.\n"
    "2. [원문-도착지 관계 및 어휘 정밀성]: source_vs_destination_relation이 exact_heading_match이면 표준 한국어 대역어나 정착된 한글 외래어를 유지하고 도착 화면 본문의 사전적 정의·코드 예시로 풀어쓰지 마세요. expanded_in_destination_heading인 안내·분류 링크는 도착지 제목·목차가 보충해 주는 대상을 자연스럽게 반영하되, 원문의 핵심 전문용어·고유명사를 일반어로 흐리지 마세요. destination_heading_paraphrased_or_redirected이면 도착 화면의 실제 포괄 범위로 다의성·관용구를 해소하되 원문에 담긴 핵심 도메인 용어는 보존하세요.\n"
    "3. [탐색 링크의 포괄 범위 및 한국어 UI 관용성]: 메뉴·푸터 링크는 클릭 후 도착 화면의 실제 섹션 구성을 폭넓게 포괄하는 자연스러운 한국어 웹 UI 명칭(정착된 한글 외래어 표기 포함)을 사용하되, 약어·고유 브랜드가 아닌 일반 영단어를 영문 알파벳 그대로 남기지 마세요. 클릭 후 보안 검증 화면이 뜬 경우에는 클릭 전 상위 제목·형제 분류·URL만 근거로 삼으세요."
)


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


def build_v2_and_v3_headers(capture_dir: Path, row: dict) -> tuple[dict, dict]:
    history = p.read(capture_dir / "history.json")
    before = history["location"]["snapshot"]
    s0_view = (capture_dir / "snapshots" / f"{before}.view.html").read_text(encoding="utf-8", errors="replace")

    pre_v2 = extract_preclick_hierarchy(s0_view, history["location"], row["source"])
    pre_v2["url"] = history["snapshots"][before]["url"]
    pre_v2["title"] = history["snapshots"][before]["title"]

    pre_v3 = dict(pre_v2)
    soup = BeautifulSoup(s0_view, "html.parser")
    eid = history["location"].get("element_id", "")
    target_el = soup.find(attrs={"data-element": eid}) if eid else None
    if target_el is None:
        for el in soup.find_all(True):
            if _norm(el.get_text(" ")) == row["source"]:
                target_el = el
                break
    if target_el is not None:
        tight = extract_tight_siblings(target_el)
        if tight:
            pre_v3["parallel_sibling_labels"] = tight

    step = _conditional_click(history, row)
    url_after = title_after = s1_view = None
    if step is not None:
        after = step["after"]
        url_after = history["snapshots"][after]["url"]
        title_after = history["snapshots"][after]["title"]
        s1_view = (capture_dir / "snapshots" / f"{after}.view.html").read_text(encoding="utf-8", errors="replace")

    edge_type, edge_note = classify_transition_edge(
        history["snapshots"][before]["url"], url_after, title_after, s1_view, step
    )
    post_v3 = None
    post_v2 = None
    if step is not None and edge_type != "blocked_by_security_verification":
        post_v3 = extract_postclick_outline(s1_view or "", title_after or "")
        post_v2 = {
            k: post_v3[k]
            for k in ("title_after", "primary_headings_h1", "concise_section_headings", "active_or_selected_controls")
        }

    relation = compute_source_vs_destination_relation(row["source"], post_v3)

    header_v2 = {
        "preclick_ui_hierarchy": pre_v2,
        "transition_edge_type": edge_type,
        **({"transition_note": edge_note} if edge_note else {}),
        "postclick_structural_outline": post_v2,
    }
    header_v3 = {
        "preclick_ui_hierarchy": pre_v3,
        "transition_edge_type": edge_type,
        "source_vs_destination_relation": relation,
        **({"transition_note": edge_note} if edge_note else {}),
        "postclick_structural_outline": post_v3,
    }
    return header_v2, header_v3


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


def prepare():
    baseline = defaultdict(dict)
    for r in control.records(control.BASE / "scores.csv"):
        if r["dataset"] != DATASET:
            continue
        group = baseline[r["id"]]
        if r["method"] in group:
            raise ValueError(f"Duplicate baseline: {r['id']}, {r['method']}")
        group[r["method"]] = r

    targets = [r for r in p.load_targets() if r["dataset"] == DATASET]
    if set(baseline) != {r["id"] for r in targets}:
        raise ValueError("Target IDs differ from the archived experiment")

    templates = {}
    prompts = {m: {} for m in NEW_METHODS}
    headers_v3 = {}

    for row in targets:
        key = row["id"]
        group = baseline[key]
        if set(group) != set(p.METHODS):
            raise ValueError(f"{key}: incomplete baseline")
        capture = group["graph_agent"]["capture_source"]
        folder = {"live": "ui-200", "dataset_snapshot": "ui-200-snapshot-supplement"}[capture]
        item_dir = control.RUNS / folder / SUBDIR / key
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
                raise ValueError(f"{key}: reconstructed prompt differs from the scored baseline")
        templates[key] = template

        ctx_msgs = control.translation_prompt(row, mode, template)
        prompts["judge_context_only"][key] = ctx_msgs

        header_v2, header_v3 = build_v2_and_v3_headers(item_dir / "capture", row)
        headers_v3[key] = header_v3
        orig_user = ctx_msgs[-1]["content"]

        prompts["hierarchy_v2"][key] = [
            {"role": "system", "content": SYSTEM + HIERARCHY_V2_INSTRUCTION},
            {"role": "user", "content": prepend_graph_header(orig_user, header_v2)},
        ]
        prompts["hierarchy_v3_clean_graph"][key] = [
            {"role": "system", "content": SYSTEM + HIERARCHY_V3_INSTRUCTION},
            {"role": "user", "content": prepend_graph_header(orig_user, header_v3)},
        ]
    return baseline, templates, prompts, headers_v3


def translate_all_batch(
    prompts: dict[str, dict[str, list[dict[str, str]]]],
    baseline: dict,
    cache: Path = CACHE,
    batch_size: int = MAX_REQUESTS,
) -> dict[str, dict[str, dict]]:
    """Translate all uncached (method, key) requests in a single OpenAI Batch job."""
    cache.mkdir(parents=True, exist_ok=True)
    translations = {m: {} for m in NEW_METHODS}
    remaining = []

    for method in NEW_METHODS:
        mdir = cache / method
        mdir.mkdir(parents=True, exist_ok=True)
        for key in sorted(prompts[method]):
            msgs = prompts[method][key]
            digest = sha256(json.dumps([p.MODEL, p.EFFORT, msgs], ensure_ascii=False).encode()).hexdigest()
            path = mdir / f"{key}.json"
            if path.exists():
                cached = p.read(path)
                if cached["prompt_sha256"] == digest:
                    translations[method][key] = cached
                    continue
            remaining.append((method, key, msgs, digest))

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
        for method, key, msgs, digest in remaining:
            item_name = f"{SUBDIR}/{key}"
            body = dict(model=p.MODEL, reasoning={"effort": p.EFFORT}, input=msgs, store=False)
            req_id = sha256(json.dumps([item_name, method, body], sort_keys=True, ensure_ascii=False).encode()).hexdigest()
            answer = queue.request(item_name, method, msgs)
            pending_items.append([method, key, item_name, msgs, digest, req_id, answer])

        if queue.pending:
            print(f"OpenAI Batch: submitting {len(queue.pending)} requests across {len(NEW_METHODS)} methods", flush=True)
            queue.flush()
            for entry in pending_items:
                if entry[6] is None:
                    entry[6] = queue.request(entry[2], entry[0], entry[3])

        for method, key, item_name, _, digest, req_id, answer in pending_items:
            if answer is None:
                raise RuntimeError(f"{method}/{key}: batch completed without answer")
            text = answer.strip()
            source = baseline[key]["source_only"]["source"]
            if text.lower() != source.lower() and not any("가" <= char <= "힣" for char in text):
                queue.reject(item_name, method, f"invalid Korean translation {text!r}")
                raise ValueError(f"{method}/{key}: invalid Korean translation {text!r}")
            model, response_id, usage = _batch_usage_meta(db, req_id)
            result = dict(
                id=key,
                method=method,
                translation=text,
                prompt_sha256=digest,
                model=model,
                response_id=response_id,
                usage=usage,
            )
            p.save(cache / method / f"{key}.json", result)
            translations[method][key] = result
    return translations


def archived_ui_ratings() -> dict[str, tuple[int, str, str]]:
    ratings = {}
    for folder in ("ui-200-snapshot-supplement", "ui-200"):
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


def score_all(baseline: dict, templates: dict, translations: dict[str, dict[str, dict]]):
    archived = archived_ui_ratings()
    pending = {}
    records_new = {m: {} for m in NEW_METHODS}
    reused_baseline = 0
    reused_archived = 0

    for method in NEW_METHODS:
        for key in sorted(baseline):
            text = translations[method][key]["translation"]
            candidate = f"{DATASET}/{key}/" + sha256(text.encode()).hexdigest()
            matched = next(
                (r for m, r in baseline[key].items() if m in p.METHODS and r["translation"] == text),
                None,
            )
            judge_msgs = [dict(role="user", content=templates[key].replace("__CANDIDATE__", text))]
            fp = control.judge_fingerprint(candidate, judge_msgs)
            if matched:
                reused_baseline += 1
                records_new[method][key] = dict(
                    translation=text,
                    score=int(matched["score"]),
                    returned_judge=matched["returned_judge"],
                    fingerprint=matched["fingerprint"],
                    score_origin="shared_baseline",
                )
            elif fp in archived:
                reused_archived += 1
                sc, model, _ = archived[fp]
                records_new[method][key] = dict(
                    translation=text,
                    score=int(sc),
                    returned_judge=model,
                    fingerprint=fp,
                    score_origin="archived_sqlite",
                )
            else:
                if candidate not in pending:
                    pending[candidate] = judge_msgs
                records_new[method][key] = dict(
                    translation=text,
                    candidate=candidate,
                    score_origin="new_judge",
                )

    print(
        f"Judge: {len(pending)} unique new candidates to score "
        f"(reused baseline={reused_baseline}, archived_sqlite={reused_archived}, "
        f"cross-method dedup={300 - reused_baseline - reused_archived - len(pending)})",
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
        for key, rec in records_new[method].items():
            if "candidate" in rec:
                val, model, _, fp = ratings[rec["candidate"]]
                rec.update(score=int(val), returned_judge=model, fingerprint=fp)
            baseline[key][method] = rec


def report(baseline: dict, headers_v3: dict, translations: dict[str, dict[str, dict]]):
    base_tokens = {
        r["method"]: int(r["total_tokens"])
        for r in control.records(control.BASE / "tokens-by-method.csv")
        if r["dataset"] == DATASET
    }
    avg_tokens = {m: base_tokens[m] / 100.0 for m in p.METHODS}
    for m in NEW_METHODS:
        avg_tokens[m] = sum(translations[m][k]["usage"]["total_tokens"] for k in baseline) / 100.0

    rows = []
    for key in sorted(baseline):
        group = baseline[key]
        ctx_sc = int(group["judge_context_only"]["score"])
        g_sc = int(group["graph_agent"]["score"])
        v2_sc = int(group["hierarchy_v2"]["score"])
        v3_sc = int(group["hierarchy_v3_clean_graph"]["score"])
        row = dict(
            id=key,
            source=group["source_only"]["source"],
            context_mode=group["graph_agent"]["context_mode"],
            capture_source=group["graph_agent"]["capture_source"],
            transition_edge_type=headers_v3[key]["transition_edge_type"],
            source_vs_destination_relation=headers_v3[key]["source_vs_destination_relation"],
        )
        for m in ALL_METHODS:
            row[f"{m}_translation"] = group[m]["translation"]
            row[f"{m}_score"] = int(group[m]["score"])
        for m in NEW_METHODS:
            row[f"{m}_origin"] = group[m]["score_origin"]
            row[f"{m}_tokens"] = translations[m][key]["usage"]["total_tokens"]
        row["v2_delta_vs_ctx"] = v2_sc - ctx_sc
        row["v3_delta_vs_ctx"] = v3_sc - ctx_sc
        row["v2_delta_vs_graph"] = v2_sc - g_sc
        row["v3_delta_vs_graph"] = v3_sc - g_sc
        row["v3_delta_vs_v2"] = v3_sc - v2_sc
        rows.append(row)

    OUT.mkdir(parents=True, exist_ok=True)
    p.write_csv(OUT / "paired.csv", rows[0].keys(), rows)

    def wtl(diffs):
        return dict(improved=sum(d > 0 for d in diffs), tied=diffs.count(0), declined=sum(d < 0 for d in diffs))

    methods_summary = {}
    for m in ALL_METHODS:
        scores = [int(baseline[k][m]["score"]) for k in sorted(baseline)]
        methods_summary[m] = dict(
            mean=mean(scores),
            distribution=dict(sorted(Counter(scores).items())),
            avg_tokens_per_item=round(avg_tokens[m], 2),
        )

    summary = dict(
        dataset=DATASET,
        n=len(rows),
        methods=methods_summary,
        comparisons=dict(
            judge_context_only_vs_graph_agent=wtl([r["judge_context_only_score"] - r["graph_agent_score"] for r in rows]),
            hierarchy_v2_vs_judge_context_only=wtl([r["v2_delta_vs_ctx"] for r in rows]),
            hierarchy_v3_vs_judge_context_only=wtl([r["v3_delta_vs_ctx"] for r in rows]),
            hierarchy_v2_vs_graph_agent=wtl([r["v2_delta_vs_graph"] for r in rows]),
            hierarchy_v3_vs_graph_agent=wtl([r["v3_delta_vs_graph"] for r in rows]),
            hierarchy_v3_vs_hierarchy_v2=wtl([r["v3_delta_vs_v2"] for r in rows]),
        ),
        transition_edge_counts=dict(Counter(r["transition_edge_type"] for r in rows)),
        relation_counts=dict(Counter(r["source_vs_destination_relation"] for r in rows)),
    )
    p.save(OUT / "summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Verify captures, fingerprints, and prompts offline")
    parser.add_argument(
        "--batch-size",
        type=int,
        default=MAX_REQUESTS,
        help=f"Maximum OpenAI requests per batch file (1..{MAX_REQUESTS})",
    )
    args = parser.parse_args()
    if not 1 <= args.batch_size <= MAX_REQUESTS:
        parser.error(f"--batch-size must be between 1 and {MAX_REQUESTS}")

    baseline, templates, prompts, headers_v3 = prepare()
    print(
        f"Verified {len(baseline)} captures, {len(baseline)*3} archived judge fingerprints, "
        f"and {sum(len(v) for v in prompts.values())} new prompts.",
        flush=True,
    )
    if args.check:
        return

    translations = translate_all_batch(prompts, baseline, cache=CACHE, batch_size=args.batch_size)
    score_all(baseline, templates, translations)
    report(baseline, headers_v3, translations)


if __name__ == "__main__":
    main()
