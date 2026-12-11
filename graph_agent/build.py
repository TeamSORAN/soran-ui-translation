"""Chronological GraphPilot Algorithm 1, independent of the browser."""

import sqlite3
from urllib.parse import urlsplit

from common import digest
from models import MODEL, SYSTEM, TEMPLATES, messages


class FunctionCache:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS functions (key TEXT PRIMARY KEY, description TEXT NOT NULL)"
        )
        self.hits = 0
        self.reused = []

    def resolve(self, key, query, on_hit):
        row = self.db.execute("SELECT description FROM functions WHERE key=?", (key,)).fetchone()
        if row:
            self.hits += 1
            self.reused.append(on_hit(row[0]))
            return row[0]
        answer = query()
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO functions VALUES (?,?)", (key, answer))
        return self.db.execute("SELECT description FROM functions WHERE key=?", (key,)).fetchone()[0]


def build(history, html, ask, cache, model=None):
    steps = history["steps"]
    if not steps:
        raise ValueError("Empty history")
    pages, elements, transitions, observations, trace = {}, {}, [], [], []
    target = history["target"]
    origin = urlsplit(target["url"])
    namespace = (
        target["site"],
        origin.scheme,
        origin.netloc,
        model or MODEL,
        history.get("view_policy", "web-id-v1"),
    )

    def function(kind, ids, data):
        key = repr((*namespace, digest(SYSTEM + TEMPLATES[kind]), kind, *ids))
        return cache.resolve(
            key,
            lambda: ask(kind, data),
            lambda answer: {"stage": kind, "messages": messages(kind, data), "answer": answer},
        )

    for i, step in enumerate(steps):
        prev = steps[i - 1] if i else None
        before, after, action = step["before"], step["after"], step["action"]
        element = action["element_id"]
        terminal = i == len(steps) - 1
        if prev and prev["after"] != before:
            raise ValueError("Disconnected history")
        if terminal:
            if action != {"type": "stop", "element_id": 0} or after != before:
                raise ValueError("Expected terminal stop/0 on current snapshot")
        elif action["type"] not in ("click", "text") or not element:
            raise ValueError("Invalid nonterminal action")

        def page_id(ref):
            return history["snapshots"][ref]["page_id"]

        current, following = page_id(before), page_id(after)
        trace.append(
            {
                "previous": page_id(prev["before"]) if prev else None,
                "current": current,
                "next": following,
                "action": action,
            }
        )
        context = {"current_html": html(before), "current_action": action, "next_html": html(after)}
        if current not in pages:
            data = dict(
                previous_html=html(prev["before"]) if prev else None,
                previous_action=prev["action"] if prev else None,
                **context,
            )
            pages[current] = function("QueryPageFunction", (current,), data)

        pair = (current, element)
        if element and pair not in elements:
            elements[pair] = function("QueryElementFunction", pair, context)
            transitions.append({"page_id": current, "element_id": element, "next_page_id": following})
        elif element:
            observations.append(
                {
                    "step": i + 1,
                    "page_id": current,
                    "element_id": element,
                    "next_page_id": following,
                    "before": before,
                    "after": after,
                }
            )
    return {
        "pages": [{"page_id": k, "page_function": v} for k, v in pages.items()],
        "elements": [
            {"page_id": p, "element_id": e, "element_function": v} for (p, e), v in elements.items()
        ],
        "transitions": transitions,
        "additional_observations": observations,
        "trace": trace,
    }


def translation_input(history, graph):
    return {
        "english_source": history["target"]["source"],
        "target": history["location"],
        "marked_surrounding_html": history["nearby_html"],
        "interpreted_page_functions": graph["pages"],
        "interpreted_element_functions": graph["elements"],
        "observed_transitions": graph["transitions"],
        "additional_observations": graph["additional_observations"],
        "observed_changes": [
            {
                "step": i + 1,
                "action": s["action"],
                "scope": s["changes"]["action_scope"],
                "within_scope": s["changes"]["within_scope"],
                **(
                    {"route_changed": s["changes"]["url_before"] != s["changes"]["url_after"]}
                    if "model_view" in history
                    else {k: s["changes"][k] for k in ("url_before", "url_after")}
                ),
            }
            for i, s in enumerate(history["steps"])
            if "changes" in s
        ],
    }
