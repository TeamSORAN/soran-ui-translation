"""Apply the paper's preprocessing to the exact text node marked by the browser."""
from pathlib import Path
from html import escape
import sys

from bs4 import BeautifulSoup

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "graph_agent/vendor/joe_shin"))
from process_html import clean, inject_translate_tag, extract_translate_tag

if __name__ == "__main__":
    soup = clean(BeautifulSoup(sys.stdin.read(), "html.parser"))
    sentinel = "SURVEY_TARGET_LITERAL"
    fragment = extract_translate_tag(inject_translate_tag(soup, sentinel, "TRAN"), "TRAN_0", 512, 512)
    if fragment.count(sentinel) != 1:
        raise ValueError("Ambiguous target in captured HTML")
    sys.stdout.write(fragment.replace(sentinel, escape(sys.argv[1])))

