"""Live graph_agent collection and the three paired translation conditions."""

import importlib.util
from hashlib import sha256
import json
from contextlib import closing
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile, mkdtemp

from evaluation.dom_context import (
    _conditional_click, build_blind_dom_judge_messages, build_observed_changes, clip_postclick_view,
)
from evaluation.openai_client import REPO_ROOT
from evaluation.openai_batch import MODEL, EFFORT

PAPER = REPO_ROOT / "contextless-web-translation"
sys.path[:0] = [str(REPO_ROOT / "graph_agent"), str(PAPER)]
from build import FunctionCache, build, translation_input
from common import dump, read
from explore import ExplorationPending, explore
from models import SYSTEM, TRANSLATE_INSTRUCTION, messages
from translation_html import set_translation_html

# Both repositories have a run.py. Load the authors' actual runner under its own name.
spec = importlib.util.spec_from_file_location("joe_shin_benchmark", PAPER / "run.py")
paper = importlib.util.module_from_spec(spec)
spec.loader.exec_module(paper)

METHODS = ("graph_agent", "html_qa", "source_only")


def save(path, value):
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as tmp:
        json.dump(value, tmp, ensure_ascii=False, indent=2)
        tmp.write("\n")
    Path(tmp.name).replace(path)


def graph_messages(kind, data):
    return [dict(role=role, content=text) for role, text in messages(kind, data)]


def source_messages(source):
    return [dict(role="system", content=SYSTEM + TRANSLATE_INSTRUCTION),
            dict(role="user", content=dump({"english_source": source}))]


def paper_sample(folder, history):
    snapshot = history["location"]["snapshot"]
    return dict(original=history["target"]["source"], source_language="en", target_language="ko",
                html_path=str((folder / "snapshots" / f"{snapshot}.raw.html").resolve()))


def collect(item, row, request):
    folder = item / "capture"
    if folder.is_dir():
        return folder, read(folder / "history.json")
    attempt = Path(mkdtemp(prefix="attempt-", dir=item))
    target = {k: row[k] for k in ("site", "url", "source")}
    checkpoint = item / "navigation.json"
    previous = read(checkpoint) if checkpoint.exists() else []
    path = []

    def navigate(kind, data):
        prompt = graph_messages(kind, data)
        fingerprint = sha256(dump(prompt).encode()).hexdigest()
        index = len(path)
        if index < len(previous) and previous[index] != fingerprint:
            save(checkpoint, path)
            raise ValueError("Navigation candidates changed during batch wait. Retry this item.")
        path.append(fingerprint)
        answer = request(kind, prompt)
        if answer is None:
            save(checkpoint, path)
            raise ExplorationPending()
        return answer

    history = explore(target, attempt, navigate)
    if history["status"] not in ("observed_change", "no_visible_change", "static_evidence"):
        raise ValueError(f"{history['status']} ({attempt.name}): {history.get('error', '')}")
    if history["location"]["role"] != row["role"]:
        raise ValueError(f"Element role changed ({attempt.name}): {history['location']['role']}")
    _conditional_click(history, row)
    # explore normally attaches the verified HTML only for observed/static outcomes.
    if history["status"] == "no_visible_change":
        set_translation_html(history, attempt)
        save(attempt / "history.json", history)
    html = paper.fragment(paper_sample(attempt, history))
    if html != history["nearby_html"]:
        raise ValueError(f"Graph and paper marked different HTML ({attempt.name})")
    attempt.rename(folder)
    return folder, history


def translate_item(item, row, request, reject):
    """Queue all independent operations. Return True once all three artifacts exist."""
    item.mkdir(parents=True, exist_ok=True)
    try:
        capture, history = collect(item, row, request)
    except ExplorationPending:
        return False

    def visible(ref):
        return (capture / "snapshots" / f"{ref}.view.html").read_text(encoding="utf-8")

    for method in METHODS:
        result = item / f"{method}.json"
        if result.exists():
            continue
        if method == "graph_agent":
            graph_file = item / "graph.json"
            if not graph_file.exists():
                # Page/element annotations depend on captured DOM, never on each
                # other. Enumerate all with build(); publish only a resolved graph.
                missing = False
                def annotate(kind, data):
                    nonlocal missing
                    answer = request(kind, graph_messages(kind, data))
                    if answer is None:
                        missing = True
                        return ""
                    return answer
                cache = FunctionCache(":memory:")
                with closing(cache.db):
                    graph = build(history, visible, annotate, cache, model=MODEL)
                if missing:
                    continue
                save(graph_file, graph)
            stage = "Translate"
            prompt = graph_messages(stage, translation_input(history, read(graph_file)))
        elif method == "html_qa":
            sample = paper_sample(capture, history)
            stage = method
            prompt = paper.qa_messages(sample, paper.fragment(sample))
        else:
            stage = method
            prompt = source_messages(row["source"])
        answer = request(stage, prompt)
        if answer is None:
            continue
        translation = paper.parse_translation(answer) if method == "html_qa" else answer
        if not translation or (translation != row["source"] and
                               not any("가" <= c <= "힣" for c in translation)):
            reject(stage, "invalid Korean translation")
            raise ValueError(f"{method}: invalid Korean translation (see openai-batch.sqlite)")
        save(result, dict(method=method, source=row["source"], translation=translation, model=MODEL))
    return all((item / f"{m}.json").exists() for m in METHODS)


def judge_context(item, row):
    capture = item / "capture"
    history = read(capture / "history.json")
    step = _conditional_click(history, row)
    sample = paper_sample(capture, history)
    if step is None:
        return "before_only", lambda text: paper.judge_messages(sample, text)
    path = capture / "snapshots" / f"{step['after']}.view.html"
    view, _ = clip_postclick_view(path)
    if not view.strip():
        raise ValueError(f"Empty post-click DOM: {path}")
    ctx = dict(pre_window=512, preclick_html_512=paper.fragment(sample, 512),
               observed_changes=build_observed_changes(history, history["target"], step),
               postclick_snapshot=path.name, postclick_view_html=view)
    return "before_after", lambda text: build_blind_dom_judge_messages(ctx, text)
