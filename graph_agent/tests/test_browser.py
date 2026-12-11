"""Local browser integration, using a synthetic UI and a fixed navigation response."""

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import dump
from explore import SCREEN, explore, identity
from playwright.sync_api import sync_playwright


class BrowserTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def run_page(self, html, source, limit=3):
        page = self.root / "page.html"
        page.write_text(html)
        output = self.root / "out"
        output.mkdir()

        def fixed_navigation(kind, data):
            self.assertEqual(kind, "Explore")
            choice = next(c for c in data["candidates"] if c["name"] == "Open")
            return dump({"element_id": choice["element_id"], "reason": "fixture navigation"})

        return explore(
            {"site": "test", "url": page.as_uri(), "source": source}, output, fixed_navigation, limit
        )

    def test_open_panel_then_read_static_time(self):
        h = self.run_page(
            """<button onclick="document.querySelector('dialog').showModal()">Open</button>
           <dialog><a href="/event"><time>1p</time> Appointment</a></dialog>""",
            "1p",
        )
        self.assertEqual(h["status"], "static_evidence")
        self.assertEqual([s["action"]["type"] for s in h["steps"]], ["click", "stop"])
        self.assertRegex(h["nearby_html"], r"<TRAN_0>\s*1p\s*</TRAN_0>")
        self.assertEqual(h["translation_html"]["source_snapshot"], "snapshots/s1.raw.html")
        self.assertNotEqual(h["snapshots"]["s0"]["page_id"], h["snapshots"]["s1"]["page_id"])

    def test_ambiguous_buttons(self):
        h = self.run_page("<button>Add</button><button>Add</button>", "Add")
        self.assertEqual(h["status"], "ambiguous_target")
        self.assertEqual(len(h["candidates"]), 2)
        self.assertEqual(len(h["steps"]), 1)

    def test_budget(self):
        h = self.run_page("<button>Open</button>", "Unknown", limit=0)
        self.assertEqual(h["status"], "limit_reached")
        self.assertEqual(len(h["steps"]), 1)

    def test_time_dom_ids_and_selected_tab(self):
        env = dict(os.environ)
        libs = Path.home() / ".cache/ms-playwright/libs"
        if libs.exists():
            env["LD_LIBRARY_PATH"] = str(libs) + ":" + env.get("LD_LIBRARY_PATH", "")
        with sync_playwright() as pw:
            b = pw.chromium.launch(env=env)
            p = b.new_page()
            p.set_content(
                '<h1 id="random">12:31</h1><button role="tab" aria-selected="false">Info</button>'
            )

            def state():
                s = p.evaluate(SCREEN, "Info")
                return identity(s["url"], s["signature"]), s["matches"][0]["element_id"]

            before = state()
            p.locator("h1").evaluate("e=>{e.id='different'; e.textContent='13:32'}")
            self.assertEqual(before, state())
            p.locator("button").evaluate("e=>e.setAttribute('aria-selected','true')")
            self.assertNotEqual(before[0], state()[0])
            self.assertEqual(before[1], state()[1])
