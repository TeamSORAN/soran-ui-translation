import sys
import unittest
from copy import deepcopy
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from build import FunctionCache, build
from common import read


class ReplayTests(unittest.TestCase):
    def setUp(self):
        self.h = read(Path(__file__).with_name("short-history.json"))
        self.cache = FunctionCache(":memory:")
        self.addCleanup(self.cache.db.close)
        self.calls = []

    def ask(self, kind, data):
        self.calls.append((kind, data))
        return "fixed test response"

    def graph(self):
        return build(self.h, lambda s: self.h["snapshots"][s]["html"], self.ask, self.cache)

    def test_order_arguments_and_edge_guard(self):
        g = self.graph()
        self.assertEqual(
            [k for k, _ in self.calls],
            [
                "QueryPageFunction",
                "QueryElementFunction",
                "QueryPageFunction",
                "QueryElementFunction",
                "QueryPageFunction",
            ],
        )
        steps = self.h["steps"]
        a, b, c = [self.h["snapshots"][key]["html"] for key in "abc"]
        first = {"current_html": a, "current_action": steps[0]["action"], "next_html": a}
        self.assertEqual(self.calls[0][1], dict(previous_html=None, previous_action=None, **first))
        self.assertEqual(self.calls[1][1], first)
        mid = {"current_html": b, "current_action": steps[2]["action"], "next_html": c}
        self.assertEqual(
            self.calls[2][1], dict(previous_html=a, previous_action=steps[1]["action"], **mid)
        )
        self.assertEqual(self.calls[3][1], mid)
        self.assertEqual(
            self.calls[4][1],
            {
                "previous_html": b,
                "previous_action": steps[2]["action"],
                "current_html": c,
                "current_action": steps[-1]["action"],
                "next_html": c,
            },
        )
        self.assertEqual(
            [(s["previous"], s["current"], s["next"]) for s in g["trace"]],
            [(None, "A", "A"), ("A", "A", "B"), ("A", "B", "C"), ("B", "C", "C")],
        )
        self.assertEqual(
            g["transitions"],
            [
                {"page_id": "A", "element_id": "toggle", "next_page_id": "A"},
                {"page_id": "B", "element_id": "name", "next_page_id": "C"},
            ],
        )
        self.assertEqual([e["element_id"] for e in g["elements"]], ["toggle", "name"])
        self.assertEqual(g["additional_observations"][0]["next_page_id"], "B")

    def test_shared_descriptions_still_create_local_edges(self):
        first = self.graph()
        self.h["target"]["source"] = "Name"
        self.h["steps"][0]["after"] = "b"
        del self.h["steps"][1]
        self.calls.clear()
        second = self.graph()
        self.assertEqual(self.calls, [])
        self.assertEqual(self.cache.hits, 5)
        self.assertEqual(first["pages"], second["pages"])
        self.assertEqual(first["elements"], second["elements"])
        self.assertEqual(second["transitions"][0]["next_page_id"], "B")

    def test_stop_only_and_invalid_history(self):
        original = deepcopy(self.h["steps"])
        self.h["steps"] = original[-1:]
        graph = self.graph()
        self.assertEqual([p["page_id"] for p in graph["pages"]], ["C"])
        self.assertFalse(graph["elements"] or graph["transitions"])
        for invalid in [original[:-1], [original[0], original[-1]]]:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.h["steps"] = invalid
                self.graph()
