import tempfile
import unittest
from pathlib import Path

from translation_html import fragment, set_translation_html


class TranslationHtmlTests(unittest.TestCase):
    def test_reference_window_boundaries_and_unicode(self):
        document = '<html><i>' + '가' * 200 + '</i><button id="one">Add Job</button><p>' + '끝' * 200 + '</p></html>'
        result = fragment(document, "Add Job", {"selector": "#one"})
        left, rest = result.split("<TRAN_0>")
        content, right = rest.split("</TRAN_0>")
        self.assertEqual((len(left), len(right)), (128, 128))
        self.assertEqual(content.strip(), "Add Job")
        self.assertNotIn('id=', result)

    def test_first_occurrence_must_belong_to_selected_element(self):
        document = '<html><span hidden>Open</span><button>Open</button></html>'
        with self.assertRaisesRegex(ValueError, "target_mismatch"):
            fragment(document, "Open", {"selector": "button"})
        with self.assertRaisesRegex(ValueError, "target_not_found"):
            fragment('<html><input aria-label="Open"></html>', "Open", {"selector": "input"})

    def test_local_snapshot_preserves_minimal_ui_consent(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp)
            (archive / "snapshots").mkdir()
            (archive / "snapshots/s0.raw.html").write_text("<html><p>PRIVATE BODY</p><b>by</b></html>")
            (archive / "snapshots/s0.view.html").write_text('<main><span data-element="by #1">by</span></main>')
            history = {"target": {"url": "http://localhost/", "source": "by"},
                       "location": {"snapshot": "s0", "element_id": "by #1"}}
            set_translation_html(history, archive)
            self.assertEqual(history["translation_html"]["input_kind"], "wrapped_allowlisted_ui")
            self.assertIn("<TRAN_0>", history["nearby_html"])
            self.assertNotIn("PRIVATE", history["nearby_html"])
