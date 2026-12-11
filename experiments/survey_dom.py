"""Bind each survey target to its recorded target action before preparing blind messages."""
import csv
from html import unescape
import json
from pathlib import Path
import re
import sys

from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from evaluation.dom_context import build_blind_dom_judge_messages, build_observed_changes, clip_postclick_view

BENCHMARK = ROOT / "experiments/judge-selection"
BATCH = ROOT / "graph_agent/batch30"
TARGET = re.compile(r"<TRAN_0>\s*(.*?)\s*</TRAN_0>", re.S)


def validate_fragment(fragment, source):
    hits = list(TARGET.finditer(fragment))
    if (len(hits) != 1 or unescape(hits[0][1]).strip().casefold() != source.strip().casefold()
            or hits[0].start() > 512 or len(fragment) - hits[0].end() > 512):
        raise ValueError(f"Expected a ±512 fragment marking {source!r}")
    return fragment


def target_context(question, site, source, frozen_pre, batch):
    captured = BENCHMARK / "captures" / str(question) / "history.json"
    if captured.is_file():
        path = captured
    elif question in batch:
        path = (BATCH / batch[question]["history"]).resolve()
    else:
        raise ValueError(f"Missing capture for survey question {question}")
    history = json.loads(path.read_text(encoding="utf-8"))
    if (history["target"]["site"], history["target"]["source"]) != (site, source):
        raise ValueError(f"History belongs to a different survey target: {question}")
    status = history["status"]
    location = history.get("location") or {}
    if status == "ambiguous_target" and (site, source) == ("Umami", "Traffic"):
        # The frozen question marks the sidebar span immediately before Overview, not the h2 card.
        spans = [c for c in history["candidates"] if c["name"] == source and c["role"] == "span"]
        if (len(spans) == 1 and spans[0]["active"] is False and
                re.search(r"<span>\s*<TRAN_0>\s*Traffic\s*</TRAN_0>\s*</span>\s*<span>\s*Overview", frozen_pre)):
            status = "static_sidebar_label"
    pre_source = "experiments/judge-selection/benchmark/prompts.jsonl"
    snapshots = path.parent / "snapshots"
    audit = dict(question=question, site=site, source=source, status=status,
                 history=path.relative_to(ROOT).as_posix(), pre_source=pre_source,
                 before=location.get("snapshot", "s0"), after="", post_view="", post_chars=0)
    if status in ("static_evidence", "static_sidebar_label", "no_visible_change"):
        if status == "static_evidence" and location.get("active") is not False:
            raise ValueError(f"Unverified static target for {question}")
        if status != "no_visible_change":
            return None, audit
    elif status != "observed_change":
        raise ValueError(f"Unresolved survey question {question}: {status}")

    steps = [s for s in history["steps"] if s["before"] == location["snapshot"]
             and s["action"]["element_id"] == location["element_id"] and s["action"]["type"] == "click"]
    if len(steps) != 1:
        raise ValueError(f"Expected one recorded target click for {question}")
    step, = steps
    before, after = step["before"], step["after"]
    pre_view = snapshots / f"{before}.view.html"
    soup = BeautifulSoup(pre_view.read_text(encoding="utf-8"), "html.parser")
    matches = soup.find_all(attrs={"data-element": location["element_id"]})
    if len(matches) != 1 or source.casefold() not in location["name"].casefold():
        raise ValueError(f"Cannot identify the surveyed control in the pre-click DOM for {question}")
    delta = step["changes"]
    for name, key in [(before, "url_before"), (after, "url_after")]:
        if history["snapshots"][name]["url"] != delta[key]:
            raise ValueError(f"Mismatched snapshot and change URLs for {question}")
    view_path = snapshots / f"{after}.view.html"
    view, length = clip_postclick_view(view_path)
    if not view.strip():
        raise ValueError(f"Empty post-click DOM for {question}")
    audit.update(after=after, post_view=view_path.relative_to(ROOT).as_posix(), post_chars=length)
    if status == "no_visible_change":
        return None, audit
    if not (delta["added"] or delta["removed"] or delta["url_before"] != delta["url_after"]):
        raise ValueError(f"Missing objective change for {question}")
    pre = frozen_pre
    if path == captured:
        pre_path = snapshots / f"{before}.fragment.html"
        pre = validate_fragment(pre_path.read_text(encoding="utf-8"), source)
        audit["pre_source"] = pre_path.relative_to(ROOT).as_posix()
    elif before != "s0":
        # A setup action precedes the Letter click. Bind the source inside the actual pre-click option.
        if not matches[0].string or not matches[0].string.startswith(source):
            raise ValueError(f"Cannot bind target in {pre_view}")
        suffix = str(matches[0].string)[len(source):]
        marker = soup.new_tag("TRAN_0")
        marker.string = source
        matches[0].clear()
        matches[0].append(marker)
        matches[0].append(suffix)
        html = str(soup)
        match = TARGET.search(html)
        pre = validate_fragment(html[max(0, match.start()-512):match.end()+512], source)
        audit["pre_source"] = pre_view.relative_to(ROOT).as_posix()
    observed = build_observed_changes(history, {"site": site, "source": source}, step)
    return dict(pre_window=512, preclick_html_512=pre, observed_changes=observed, postclick_view_html=view), audit


def survey_messages(items, frozen):
    with (BATCH / "results.csv").open(encoding="utf-8-sig", newline="") as stream:
        batch = {int(row["number"]): row for row in csv.DictReader(stream)}
    cache, audit, messages = {}, [], {}
    for item in items:
        question, candidate = item["question"], item["candidate"]
        if candidate in messages:
            continue
        original = frozen[candidate][0]["content"]
        pre = original.split("== Fragment of a webpage ==\n", 1)[1].split("\n\n== korean Translation", 1)[0]
        pre = validate_fragment(pre.rstrip("\n"), item["source"])
        if question not in cache:
            ctx, record = target_context(question, item["site"], item["source"], pre, batch)
            cache[question] = pre, ctx
            audit.append(dict(**record, mode="before_after" if ctx else "before_only"))
        expected, ctx = cache[question]
        if expected != pre:
            raise ValueError(f"Survey candidates have different pre-click context: {question}")
        messages[candidate] = build_blind_dom_judge_messages(ctx, item["translation"]) if ctx else frozen[candidate]
    return messages, audit

