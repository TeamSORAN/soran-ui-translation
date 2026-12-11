"""Prepend deterministic UI structural graph context with transition-conditioned instructions."""

from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
from urllib.parse import urlsplit

from bs4 import BeautifulSoup, Tag

from evaluation import context_control as control
from evaluation import pipeline as p
from evaluation.dom_context import _conditional_click
from evaluation.openai_batch import BatchQueue, MAX_REQUESTS
from evaluation.openai_client import resolve_openai_api_key
from models import SYSTEM

METHOD = "context_plus_structural_graph"
CACHE = control.RUNS / "eval-100-context-plus-structural-graph"
OUT = control.OUT / METHOD

TRANSITION_INSTRUCTIONS = {
    "in_page_filter_or_anchor_change": (
        "영어 원문에 해당하는 자연스럽고 간결한 한국어 웹 UI 문구 하나만 출력하세요.\n"
        "이 요소는 같은 페이지 내에서 필터·체크박스·정렬·앵커 상태를 전환하는 컨트롤입니다. 다음 원칙을 지키세요:\n"
        "1. [상위 제목 중복 금지]: 이미 상위 그룹 제목(governing_heading) 아래 놓인 하위 선택지이므로, 상위 그룹 명사(예: 임무, 상태, 유형 등)를 선택지 문구에 중복해 덧붙이지 마세요.\n"
        "2. [형제 라벨 병렬성]: parallel_sibling_labels와 문법 형태·품사·간결성을 맞추고, 원문이 뜻하는 개념을 과잉 확장하거나 설명구로 풀지 마세요."
    ),
    "in_page_ui_state_change": (
        "영어 원문에 해당하는 자연스럽고 간결한 한국어 웹 UI 문구 하나만 출력하세요.\n"
        "이 요소는 같은 페이지 내에서 탭·패널·UI 상태를 전환하는 컨트롤입니다. 다음 원칙을 지키세요:\n"
        "1. [상위 제목 중복 금지]: 이미 상위 그룹 제목(governing_heading) 아래 놓인 하위 선택지이므로, 상위 그룹 명사나 도착 영역 세부 주제를 문구에 중복해 덧붙이지 마세요.\n"
        "2. [형제 라벨 병렬성]: parallel_sibling_labels와 문법 형태·품사·간결성을 맞추고, 원문의 핵심 어휘와 간결성을 유지하세요."
    ),
    "blocked_by_security_verification": (
        "영어 원문에 해당하는 자연스럽고 간결한 한국어 웹 UI 문구 하나만 출력하세요.\n"
        "클릭 후 화면은 봇 보안 검증(Cloudflare 등) 페이지이므로 클릭 후 화면 내용은 무시하세요. "
        "오직 클릭 전 UI 구조(preclick_ui_hierarchy의 href, governing_heading, parallel_sibling_labels)와 클릭 전 HTML 문맥만 근거로 삼아 "
        "해당 분류·메뉴에 어울리는 자연스럽고 간결한 한국어 UI 라벨 하나만 출력하세요."
    ),
    "static_or_no_visible_change": (
        "영어 원문에 해당하는 자연스럽고 간결한 한국어 웹 UI 문구 하나만 출력하세요.\n"
        "클릭 후 가시적 화면 변화가 확인되지 않았으므로, 클릭 전 UI 구조(preclick_ui_hierarchy의 href, governing_heading, parallel_sibling_labels)와 "
        "클릭 전 HTML 문맥을 근거로 해당 위치와 링크 경로에 맞는 자연스럽고 간결한 한국어 UI 라벨 하나만 출력하세요."
    ),
    "route_navigation": (
        "영어 원문에 해당하는 자연스럽고 간결한 한국어 웹 UI 문구 하나만 출력하세요.\n"
        "이 요소는 다른 페이지나 문서로 이동하는 탐색 링크입니다. 제공된 UI 구조 그래프와 화면 근거를 다음 세 원칙에 따라 결합하세요:\n"
        "1. [도착지 포괄 범위 반영 및 자연스러운 한국어 UI 관용성]: 메뉴·푸터·정책·안내·기능·분류 링크는 딱딱한 축자역을 피하고, 도착 화면의 제목·섹션 목차(concise_section_headings)·실제 포괄 범위 전체를 자연스럽게 아우르는 한국어 웹 UI 명칭으로 옮기세요. 한국어 UI에서 이미 널리 정착된 한글 외래어(예: 라이선스, 프레스룸, 미디어 키트, 룩업 등)는 자연스럽게 사용하고, 표준 약어·고유 브랜드가 아닌 일반 영단어를 영문 알파벳 그대로 남기지 마세요.\n"
        "2. [전문용어·고유 섹션명의 어휘 정밀성 유지]: 원문이 표준 한국어 대역어가 있는 전문·학술·의학·기술 용어이거나 고유 섹션·채널명일 때는 핵심 어휘를 반드시 유지하세요. 도착 화면 본문의 사전적 정의·코드 예시나 더 포괄적인 상위 제목에 끌려 설명구로 풀어쓰거나 다른 일반어로 대체하지 마세요.\n"
        "3. [상단·병렬 탭의 간결성]: 형제 탭·메뉴(parallel_sibling_labels)와 나란히 놓인 간결한 내비게이션 라벨은 도착 화면의 세부 콘텐츠 명사를 과도하게 덧붙이지 말고 간결하고 충실한 라벨을 유지하세요."
    ),
}


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip()


def _control_label(el: Tag) -> str:
    text = _norm(el.get_text(" "))
    if text:
        return text
    if el.name in ("input", "select", "textarea"):
        parent_label = el.find_parent("label")
        if parent_label:
            label_text = _norm(parent_label.get_text(" "))
            if label_text:
                return label_text
    for attr in ("aria-label", "placeholder", "title"):
        if el.get(attr):
            return _norm(str(el.get(attr)))
    if el.name == "input" and el.get("type") in ("submit", "button") and el.get("value"):
        return _norm(str(el.get("value")))
    return _norm(str(el.get("value", "")))


def extract_preclick_hierarchy(s0_view_html: str, location: dict, source: str) -> dict:
    """Extract target attributes, ancestor landmarks, nearest governing heading, and sibling controls."""
    soup = BeautifulSoup(s0_view_html, "html.parser")
    eid = location.get("element_id", "")
    target_el = soup.find(attrs={"data-element": eid}) if eid else None
    if target_el is None:
        for el in soup.find_all(True):
            if _norm(el.get_text(" ")) == source:
                target_el = el
                break

    info = {
        "role": location.get("role"),
        "scope": location.get("scope"),
        "attributes": {},
        "ancestor_landmarks": [],
        "governing_heading": None,
        "parallel_sibling_labels": [],
    }
    if target_el is None:
        return info

    for attr in ("href", "type", "name", "value", "placeholder", "title",
                 "aria-label", "aria-selected", "aria-current", "data-selected"):
        if target_el.has_attr(attr):
            val = target_el[attr]
            if isinstance(val, list):
                val = " ".join(val)
            info["attributes"][attr] = str(val)[:200]

    landmarks = []
    curr = target_el.parent
    while isinstance(curr, Tag) and curr.name != "body":
        if curr.name in ("nav", "header", "footer", "aside", "main", "section",
                         "article", "form", "fieldset", "dialog", "ul", "ol", "table"):
            aria = curr.get("aria-label") or ""
            h = curr.find(["h1", "h2", "h3", "h4", "h5", "h6", "legend"])
            h_txt = _norm(h.get_text(" "))[:80] if h else ""
            desc = curr.name
            if aria:
                desc += f"[aria-label={_norm(str(aria))[:60]!r}]"
            elif h_txt and h_txt != source:
                desc += f"[heading={h_txt!r}]"
            landmarks.append(desc)
        curr = curr.parent
    info["ancestor_landmarks"] = list(reversed(landmarks))[:5]

    gov_heading = None
    prev_h = target_el.find_previous(["h1", "h2", "h3", "h4", "h5", "h6", "legend"])
    while prev_h is not None:
        txt = _norm(prev_h.get_text(" "))
        if txt and txt != source:
            gov_heading = txt[:100]
            break
        prev_h = prev_h.find_previous(["h1", "h2", "h3", "h4", "h5", "h6", "legend"])
    info["governing_heading"] = gov_heading

    group = target_el.find_parent(["ul", "ol", "fieldset", "nav", "tr"])
    if group is None:
        group = target_el.find_parent(["section", "article", "footer", "header", "aside"]) or target_el.parent
    if isinstance(group, Tag):
        sibs, seen = [], set()
        for child in group.find_all(attrs={"data-element": True}):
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
        info["parallel_sibling_labels"] = sibs
    return info


def is_bot_blocked(title_after: str, s1_view_html: str) -> bool:
    title_low = (title_after or "").lower()
    body_low = s1_view_html[:2500].lower()
    return (
        "just a moment" in title_low
        or "attention required" in title_low
        or "performing security verification" in body_low
        or "verifies you are not a bot" in body_low
    )


def classify_transition_edge(
    url_before: str,
    url_after: str | None,
    title_after: str | None,
    s1_view_html: str | None,
    step: dict | None,
) -> tuple[str, str | None]:
    if step is None:
        return "static_or_no_visible_change", None
    if is_bot_blocked(title_after or "", s1_view_html or ""):
        return (
            "blocked_by_security_verification",
            "Post-click screen showed a bot security check; rely on preclick_ui_hierarchy attributes, governing_heading, and parallel_sibling_labels.",
        )
    u0, u1 = urlsplit(url_before), urlsplit(url_after or "")
    if (u0.netloc, u0.path) != (u1.netloc, u1.path):
        return "route_navigation", None
    if u0.query != u1.query or u0.fragment != u1.fragment:
        return "in_page_filter_or_anchor_change", None
    return "in_page_ui_state_change", None


def extract_postclick_outline(s1_view_html: str, title_after: str) -> dict:
    soup = BeautifulSoup(s1_view_html, "html.parser")
    h1_list, h2_h3_list = [], []
    for h in soup.find_all(["h1", "h2", "h3", "legend"]):
        txt = _norm(h.get_text(" "))
        if not txt or len(txt) > 140:
            continue
        if h.name == "h1":
            if txt not in h1_list:
                h1_list.append(txt)
        else:
            if len(txt) <= 55 and txt not in h2_h3_list:
                h2_h3_list.append(txt)

    active_states = []
    for el in soup.find_all(True):
        if (el.get("data-selected") == "true" or el.get("aria-selected") == "true"
                or el.get("aria-current") in ("page", "true")):
            txt = _control_label(el)
            if txt and len(txt) <= 80 and txt not in active_states:
                active_states.append(txt)

    ko_links = []
    for a in soup.find_all("a", href=True):
        txt = _norm(a.get_text(" "))
        title = _norm(str(a.get("title", "")))
        href = str(a["href"])
        if "ko.wikipedia.org" in href or "ko.wiktionary" in href or any("가" <= ch <= "힣" for ch in (txt + title)):
            entry = f"{txt} ({title}) [{href[:80]}]"
            if entry not in ko_links:
                ko_links.append(entry)

    return {
        "title_after": title_after,
        "primary_headings_h1": h1_list[:2],
        "concise_section_headings": h2_h3_list[:10],
        "active_or_selected_controls": active_states[:8],
        **({"korean_reference_links_in_dom": ko_links[:4]} if ko_links else {}),
    }


def build_structural_graph_header(capture_dir: Path, row: dict) -> tuple[dict, str]:
    history = p.read(capture_dir / "history.json")
    before = history["location"]["snapshot"]
    s0_view = (capture_dir / "snapshots" / f"{before}.view.html").read_text(encoding="utf-8", errors="replace")
    pre_hierarchy = extract_preclick_hierarchy(s0_view, history["location"], row["source"])
    pre_hierarchy["url"] = history["snapshots"][before]["url"]
    pre_hierarchy["title"] = history["snapshots"][before]["title"]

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
    post_outline = None
    if step is not None and edge_type != "blocked_by_security_verification":
        post_outline = extract_postclick_outline(s1_view or "", title_after or "")

    header = {
        "preclick_ui_hierarchy": pre_hierarchy,
        "transition_edge_type": edge_type,
        **({"transition_note": edge_note} if edge_note else {}),
        "postclick_structural_outline": post_outline,
    }
    return header, edge_type


def archived_ratings() -> dict[str, tuple[int, str, str]]:
    """Load verified judge ratings from existing evaluation/runs/*/ratings.sqlite files."""
    ratings = {}
    priority = {"ui-200", "ui-200-snapshot-supplement", "eval-100-context-control"}
    for db_path in sorted(control.RUNS.rglob("ratings.sqlite")):
        with closing(sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)) as db:
            for fp, sc, model, raw in db.execute(
                "SELECT fingerprint, score, returned_model, raw FROM ratings WHERE returned_model=?",
                (p.JUDGE,),
            ):
                if fp not in ratings or db_path.parent.name in priority:
                    ratings[fp] = (int(sc), model, raw)
    return ratings


def prepare():
    baseline, inputs = control.prepare()
    refs = [r for r in control.records(control.OUT / "scores.csv") if r["method"] == control.METHOD]
    if len(refs) != 100 or {r["id"] for r in refs} != set(inputs):
        raise ValueError("Expected the 100 paired context-only ratings")
    targets = {r["id"]: r for r in p.load_targets() if r["dataset"] == control.DATASET}
    prompts, headers, edge_types = {}, {}, {}

    for ref in refs:
        key = ref["id"]
        baseline[key][control.METHOD] = ref
        folder = control.RUNS / {"live": "ui-200", "dataset_snapshot": "ui-200-snapshot-supplement"}[ref["capture_source"]]
        capture_dir = folder / "eval" / key / "capture"
        header, edge_type = build_structural_graph_header(capture_dir, targets[key])
        headers[key] = header
        edge_types[key] = edge_type

        base_msgs, _ = inputs[key]
        orig_user = base_msgs[-1]["content"]
        marker = "\n\n== Fragment of a webpage"
        head_part, sep, dom_part = orig_user.partition(marker)
        if not sep:
            raise ValueError(f"{key}: expected webpage fragment marker in control prompt")
        new_user = (
            head_part
            + "\n\n== UI Interaction Graph Structure (Role, Hierarchy & Sibling Controls) ==\n"
            + json.dumps(header, ensure_ascii=False, indent=2)
            + sep
            + dom_part
        )
        prompts[key] = [
            {"role": "system", "content": SYSTEM + TRANSITION_INSTRUCTIONS[edge_type]},
            {"role": "user", "content": new_user},
        ]
    return baseline, inputs, prompts, headers, edge_types


def _batch_usage_meta(db: sqlite3.Connection, request_id: str) -> tuple[str | None, str | None, dict]:
    row = db.execute(
        "SELECT r.raw FROM requests req JOIN results r ON req.job=r.job AND req.id=r.id WHERE req.id=?",
        (request_id,),
    ).fetchone()
    if not row:
        return p.MODEL, None, {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
    body = (json.loads(row[0]).get("response") or {}).get("body") or {}
    u = body.get("usage") or {}
    in_tok = int(u.get("input_tokens") or 0)
    out_tok = int(u.get("output_tokens") or 0)
    tot_tok = int(u.get("total_tokens") or (in_tok + out_tok))
    in_details = u.get("input_tokens_details") or {}
    usage = {
        "input_tokens": in_tok,
        "output_tokens": out_tok,
        "total_tokens": tot_tok,
        "cached_tokens": int(in_details.get("cached_tokens") or 0),
    }
    return body.get("model") or p.MODEL, body.get("id"), usage


def translate_batch(
    prompts: dict[str, list[dict[str, str]]],
    baseline: dict,
    cache: Path = CACHE,
    batch_size: int = MAX_REQUESTS,
) -> dict[str, dict]:
    """Translate uncached items via OpenAI Batch API (/v1/responses) using BatchQueue."""
    cache.mkdir(parents=True, exist_ok=True)
    translations, remaining = {}, []
    for key in sorted(prompts):
        msgs = prompts[key]
        digest = sha256(json.dumps([p.MODEL, p.EFFORT, msgs], ensure_ascii=False).encode()).hexdigest()
        path = cache / f"{key}.json"
        if path.exists():
            cached = p.read(path)
            if cached["prompt_sha256"] == digest:
                translations[key] = cached
                continue
        remaining.append((key, msgs, digest))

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

        pending_keys = {}
        for key, msgs, digest in remaining:
            item_name = f"eval/{key}"
            body = dict(model=p.MODEL, reasoning={"effort": p.EFFORT}, input=msgs, store=False)
            req_id = sha256(json.dumps([item_name, METHOD, body], sort_keys=True, ensure_ascii=False).encode()).hexdigest()
            answer = queue.request(item_name, METHOD, msgs)
            pending_keys[key] = (item_name, msgs, digest, req_id, answer)

        if queue.pending:
            print(f"OpenAI Batch: submitting {len(queue.pending)} requests for {METHOD}", flush=True)
            queue.flush()
            for key in list(pending_keys):
                item_name, msgs, digest, req_id, answer = pending_keys[key]
                if answer is None:
                    answer = queue.request(item_name, METHOD, msgs)
                    pending_keys[key] = (item_name, msgs, digest, req_id, answer)

        for key, (item_name, _, digest, req_id, answer) in pending_keys.items():
            if answer is None:
                raise RuntimeError(f"{key}: batch completed without answer")
            text = answer.strip()
            source = baseline[key][control.METHOD]["source"]
            if text.lower() != source.lower() and not any("가" <= char <= "힣" for char in text):
                queue.reject(item_name, METHOD, f"invalid Korean translation {text!r}")
                raise ValueError(f"{key}: invalid Korean translation {text!r}")
            model, response_id, usage = _batch_usage_meta(db, req_id)
            result = dict(
                id=key,
                translation=text,
                prompt_sha256=digest,
                model=model,
                response_id=response_id,
                usage=usage,
            )
            p.save(cache / f"{key}.json", result)
            translations[key] = result
    return translations


def report(baseline: dict, edge_types: dict[str, str], translations: dict[str, dict]):
    rows = []
    for key, group in sorted(baseline.items()):
        ref, graph_ref, new = group[control.METHOD], group["graph_agent"], group[METHOD]
        before, after = int(ref["score"]), int(new["score"])
        g_score = int(graph_ref["score"])
        if not (1 <= before <= 5 and 1 <= after <= 5 and new["returned_judge"] == p.JUDGE):
            raise ValueError(f"{key}: invalid score or judge")
        known_other = any(
            r["translation"] == new["translation"]
            for m, r in group.items()
            if m != METHOD and not m.startswith("archived_")
        )
        rows.append(dict(
            id=key,
            source=ref["source"],
            transition_edge_type=edge_types[key],
            context_translation=ref["translation"],
            context_score=before,
            graph_translation=graph_ref["translation"],
            graph_score=g_score,
            structural_graph_translation=new["translation"],
            structural_graph_score=after,
            delta_vs_context=after - before,
            delta_vs_graph=after - g_score,
            score_origin="shared" if known_other else ("archived" if f"archived_{METHOD}" in group and group[f"archived_{METHOD}"]["translation"] == new["translation"] else "new"),
            context_mode=ref["context_mode"],
            fingerprint=new["fingerprint"],
            translation_tokens=translations[key]["usage"]["total_tokens"],
        ))
    OUT.mkdir(parents=True, exist_ok=True)
    p.write_csv(OUT / "paired.csv", rows[0].keys(), rows)
    diffs_ctx = [r["delta_vs_context"] for r in rows]
    diffs_graph = [r["delta_vs_graph"] for r in rows]
    scores = [r["structural_graph_score"] for r in rows]
    summary = dict(
        n=len(rows),
        context_mean=sum(r["context_score"] for r in rows) / len(rows),
        graph_mean=sum(r["graph_score"] for r in rows) / len(rows),
        structural_graph_mean=sum(scores) / len(rows),
        score_distribution=dict(sorted(Counter(scores).items())),
        vs_context_only=dict(improved=sum(d > 0 for d in diffs_ctx), tied=diffs_ctx.count(0), declined=sum(d < 0 for d in diffs_ctx)),
        vs_graph_agent=dict(improved=sum(d > 0 for d in diffs_graph), tied=diffs_graph.count(0), declined=sum(d < 0 for d in diffs_graph)),
        identical_to_context=sum(r["context_translation"] == r["structural_graph_translation"] for r in rows),
        transition_edge_counts=dict(Counter(edge_types.values())),
        score_origin=dict(Counter(r["score_origin"] for r in rows)),
        avg_tokens_per_item=sum(r["translation_tokens"] for r in rows) / len(rows),
    )
    p.save(OUT / "summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Verify archived inputs and structural graphs offline")
    parser.add_argument(
        "--batch-size",
        type=int,
        default=MAX_REQUESTS,
        help=f"Maximum OpenAI requests per batch file (1..{MAX_REQUESTS})",
    )
    args = parser.parse_args()
    if not 1 <= args.batch_size <= MAX_REQUESTS:
        parser.error(f"--batch-size must be between 1 and {MAX_REQUESTS}")
    baseline, inputs, prompts, _, edge_types = prepare()
    print("Verified 100 paired control prompts and structural graphs.", flush=True)
    if args.check:
        return

    translations = translate_batch(prompts, baseline, cache=CACHE, batch_size=args.batch_size)
    print(f"Translated {len(translations)}/100 via OpenAI Batch", flush=True)

    archived = archived_ratings()
    for key, result in translations.items():
        text = result["translation"]
        if any(r["translation"] == text for r in baseline[key].values()):
            continue
        candidate = f"{control.DATASET}/{key}/" + sha256(text.encode()).hexdigest()
        messages = [dict(role="user", content=inputs[key][1].replace("__CANDIDATE__", text))]
        fp = control.judge_fingerprint(candidate, messages)
        if fp in archived:
            score, model, _ = archived[fp]
            baseline[key][f"archived_{METHOD}"] = dict(
                translation=text, score=score, returned_judge=model, fingerprint=fp
            )

    control.score(baseline, inputs, translations, method=METHOD, cache=CACHE)
    report(baseline, edge_types, translations)


if __name__ == "__main__":
    main()
