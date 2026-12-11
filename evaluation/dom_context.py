"""Objective Before/After DOM context builder & prompt templates (zero external repo deps)."""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

from bs4 import BeautifulSoup

EVALUATION_DIR = Path(__file__).resolve().parent
REPO_ROOT = EVALUATION_DIR.parent
VENDOR_PROC_HTML = REPO_ROOT / "graph_agent" / "vendor" / "joe_shin" / "process_html.py"

_proc_spec = importlib.util.spec_from_file_location("_vendored_joe_shin_process_html", VENDOR_PROC_HTML)
_proc_mod = importlib.util.module_from_spec(_proc_spec)
_proc_spec.loader.exec_module(_proc_mod)
clean_html = _proc_mod.clean
inject_translate_tag = _proc_mod.inject_translate_tag
extract_translate_tag = _proc_mod.extract_translate_tag

EVAL_CRITERIA = """1. Meaning is incorrect; the cause of the error cannot be determined.
2. Meaning is incorrect.
3. Meaning is conveyed correctly in context.
4. Meaning is correct, but the Korean expression is awkward.
5. Meaning is correct and the Korean expression sounds natural in the web context."""

_EXAMPLE_COMMENT_EN = "<!-- This is the translation example comment. -->"
_EXAMPLE_COMMENT_KO = "<!-- 번역 예시 주석입니다. -->"


def clip_postclick_view(view_html_path: Path, max_chars: int = 32000) -> tuple[str, int]:
    s1 = view_html_path.read_text(encoding="utf-8", errors="replace")
    orig_len = len(s1)
    if orig_len <= max_chars:
        return s1, orig_len
    head_len = max(0, max_chars - 4000)
    tail_len = max_chars - head_len
    head = s1[:head_len]
    tail = s1[-tail_len:] if tail_len > 0 else ""
    clipped = f"{head}\n... [truncated {orig_len - max_chars} chars from {view_html_path.name}] ...\n{tail}"
    return clipped, orig_len


def build_observed_changes(history: dict, row: dict, step: dict | None = None) -> dict:
    """Extract strictly objective pre/post DOM observations (no LLM-generated interpretations)."""
    loc = history.get("location") or {}
    snaps = history.get("snapshots") or {}
    if step is None:
        step = next((s for s in reversed(history.get("steps", [])) if "changes" in s), {})
    s0_meta = snaps.get(step.get("before", "s0")) or {}
    s1_meta = snaps.get(step.get("after", "s1")) or {}
    last = step.get("changes", {})
    within = last.get("within_scope") or {}
    return {
        "site": row["site"],
        **({"category": row["category"]} if "category" in row else {}),
        "english_source": row["source"],
        "target_role": loc.get("role", row.get("role")),
        "target_scope": loc.get("scope", row.get("scope")),
        "url_before": last.get("url_before", s0_meta.get("url")),
        "title_before": s0_meta.get("title", ""),
        "url_after": last.get("url_after", s1_meta.get("url")),
        "title_after": s1_meta.get("title", ""),
        "within_scope_added_facts": list((within.get("added") or {}).keys())[:20],
        "within_scope_removed_facts": list((within.get("removed") or {}).keys())[:20],
        "sample_page_added_facts": list((last.get("added") or {}).keys())[:30],
        "sample_page_removed_facts": list((last.get("removed") or {}).keys())[:20],
    }


def _conditional_click(history: dict, row: dict) -> dict | None:
    """Return the surveyed target click only when its recorded outcome warrants post-click evidence."""
    loc = history["location"]
    if any(history["target"][k] != row[k] for k in ("site", "source")):
        raise ValueError(f"{row['id']}: history belongs to another target")
    status = history["status"]
    if status == "static_evidence" and loc.get("active") is False:
        return None
    if status not in ("observed_change", "no_visible_change"):
        raise ValueError(f"{row['id']}: unresolved target status {status}")
    clicks = [s for s in history["steps"] if s["before"] == loc["snapshot"]
              and s["action"]["type"] == "click" and s["action"]["element_id"] == loc["element_id"]]
    if len(clicks) != 1:
        raise ValueError(f"{row['id']}: expected one recorded target click")
    step, = clicks
    delta = step["changes"]
    for ref, key in (("before", "url_before"), ("after", "url_after")):
        if history["snapshots"][step[ref]]["url"] != delta[key]:
            raise ValueError(f"{row['id']}: click and snapshot URLs differ")
    if status == "no_visible_change":
        return None
    if not (delta["added"] or delta["removed"] or delta["url_before"] != delta["url_after"]):
        raise ValueError(f"{row['id']}: observed change lacks URL or DOM evidence")
    return step


def build_item_context(
    dataset_root: Path,
    item_row: dict,
    pre_window: int = 512,
    s1_max_chars: int = 32000,
    mode: str = "dom",
) -> dict:
    """Build full evaluation context for one dataset item from saved snapshots & history."""
    item_dir = dataset_root / item_row["item_dir"]
    snapshots = item_dir / "graph_agent" / "snapshots"
    history_path = item_dir / "graph_agent" / "history.json"
    history = json.loads(history_path.read_text(encoding="utf-8"))
    step = None
    before, after = "s0", "s1"
    if mode == "conditional":
        step = _conditional_click(history, item_row)
        before = history["location"]["snapshot"]
        mode = "dom" if step else "static"
        if step:
            after = step["after"]
    elif mode == "static":
        before = (history.get("location") or {}).get("snapshot", "s0")
    elif mode != "dom":
        raise ValueError(f"Unknown context mode: {mode}")
    s0_raw_path = snapshots / f"{before}.raw.html"

    raw_html = s0_raw_path.read_text(encoding="utf-8", errors="replace")
    soup = BeautifulSoup(raw_html, "html.parser")
    marked = inject_translate_tag(clean_html(soup), item_row["source"], "TRAN")
    if marked is None:
        raise ValueError(f"target_not_found in {s0_raw_path.name} for {item_row['id']} ({item_row['source']!r})")

    frag_pre = extract_translate_tag(marked, "TRAN_0", pre_window, pre_window)
    frag_128 = extract_translate_tag(marked, "TRAN_0", 128, 128)
    if frag_pre is None or frag_128 is None:
        raise ValueError(f"extract_translate_tag failed for {item_row['id']} ({item_row['source']!r})")

    ctx = {
        "id": item_row["id"],
        "site": item_row["site"],
        "domain": item_row["domain"],
        "category": item_row["category"],
        "url": item_row["url"],
        "source": item_row["source"],
        "difference_category": item_row.get("difference_category"),
        "pre_window": pre_window,
        "preclick_html_512": frag_pre,
        "preclick_html_128": frag_128,
        "context_mode": mode,
    }
    if mode == "dom":
        path = snapshots / f"{after}.view.html"
        view, size = clip_postclick_view(path, max_chars=s1_max_chars)
        if not view.strip():
            raise ValueError(f"{item_row['id']}: empty post-click snapshot {path.name}")
        ctx.update(observed_changes=build_observed_changes(history, item_row, step),
                   postclick_view_html=view, s1_view_chars=size, postclick_snapshot=path.name)
    return ctx


def build_blind_dom_judge_messages(ctx: dict, translation: str) -> list[dict[str, str]]:
    """Blind pointwise 1-5 judge prompt using pre-click ±512 HTML + post-click DOM evidence."""
    obs_json = json.dumps(ctx["observed_changes"], ensure_ascii=False, indent=2)
    prompt = f"""You are an English-to-Korean web UI localization evaluator.
Here is:
    - a pre-click HTML fragment of a webpage where the translation target string is marked with <TRAN_0> tags (±{ctx['pre_window']} chars).
    - objective interaction & DOM changes observed after clicking the <TRAN_0> UI element.
    - the post-click visible DOM snapshot (`{ctx.get('postclick_snapshot', 's1.view.html')}`) showing the resulting screen/state.
    - a candidate Korean translation of the target string.
    - evaluation criteria for the translation.
You are required to score the Korean translation strictly based on the actual observed interactive UI function (both pre-click context and post-click DOM result).

== Fragment of a webpage (Pre-click HTML, ±{ctx['pre_window']} chars) ==
{ctx['preclick_html_512']}

== Observed Post-click Interaction & DOM Changes ==
{obs_json}

== Post-click Visible DOM ({ctx.get('postclick_snapshot', 's1.view.html')}) ==
{ctx['postclick_view_html']}

== Korean Translation of the target string ==
{translation}

== Evaluation Criteria ==
{EVAL_CRITERIA}

== Score ==
First give a brief 1-2 sentence justification in English or Korean grounded in the pre-click HTML and post-click DOM evidence.
Your final score must be an integer between 1 and 5.
Finish your answer with a newline containing ONLY: score: <score>"""
    return [{"role": "user", "content": prompt}]


def build_blind_static_judge_messages(ctx: dict, translation: str) -> list[dict[str, str]]:
    """Joe & Shin (ESWA 2026) static pre-click ±512 HTML-only blind judge prompt (for ablation)."""
    prompt = f"""Your are a english-to-korean translator.
Here is 
    - a fragment HTML of a webpage where the translation target string is marked with <TRAN_0> tag.
    - Translation of the target string in korean.
    - Evaluation criteria for the translation.
You are required to score the korean translation according to the criteria.

== Fragment of a webpage ==
{ctx['preclick_html_512']}

== korean Translation of the target string ==
{translation}

== Evaluation Criteria ==
{EVAL_CRITERIA}

== Score ==
Your answer should be a number between 1 and 5.
Finish your answer with a newline only with score in the format of "score: <score>"."""
    return [{"role": "user", "content": prompt}]


def build_prior_qa_messages(html_128: str) -> list[dict[str, str]]:
    """Joe & Shin (ESWA 2026) contextful HTML Q&A prompt using ±128 cleansed HTML."""
    return [
        {
            "role": "system",
            "content": (
                "You are an expert in translating web page into Korean considering surrounding context. "
                "It is okay to change part of speech into proper one regarding Korean websites. "
                "Translate in a natural Korean language rather than a translation tone. "
            ),
        },
        {
            "role": "user",
            "content": f"""- The following is a HTML of a website
####
{html_128}
####

#Instruction

- Find a text between <TRAN_0> and </TRAN_0> tags and translate it into Korean.
- Do not add preambles.
- Return the translated text wrapped in the same tags.
  For example, your response should be like this:
    <TRAN_0>{_EXAMPLE_COMMENT_EN}</TRAN_0> -> <TRAN_0>{_EXAMPLE_COMMENT_KO}</TRAN_0>
""",
        },
    ]


def parse_score(response: str) -> int | None:
    text = response or ""
    matches = re.findall(r"^\s*score:\s*([1-5])\s*$", text, re.MULTILINE | re.IGNORECASE)
    if matches:
        return int(matches[-1])
    fallback = re.findall(r"score\s*[:=]\s*([1-5])\b", text, re.IGNORECASE)
    return int(fallback[-1]) if fallback else None


def parse_translation(response: str) -> str | None:
    text = response or ""
    matches = re.findall(r"<TRAN_0>(.*?)</TRAN_0>", text, re.DOTALL | re.IGNORECASE)
    if matches and matches[-1].strip():
        return matches[-1].strip()
    tail = re.search(r"<TRAN_0>([^<]+)$", text, re.DOTALL | re.IGNORECASE)
    return tail[1].strip() if tail and tail[1].strip() else None
