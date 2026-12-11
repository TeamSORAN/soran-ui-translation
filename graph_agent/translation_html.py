"""HTML input compatible with Joe & Shin's run.fragment (QA, clean, window=128)."""

from uuid import uuid4
from urllib.parse import urlsplit

from bs4 import BeautifulSoup, NavigableString

from vendor.joe_shin.process_html import clean, custom_text_clean, extract_translate_tag, inject_translate_tag

REFERENCE = "62cdb7fe3bb6dd3ec07dbeca065c6e6e8c2a352a"
WINDOW = 128


def fragment(document, source, location, local_ui=False):
    soup = BeautifulSoup(document, "html.parser")
    if local_ui:
        target = soup.find(attrs={"data-element": location["element_id"]})
    else:
        selector = location.get("selector")
        target = soup.select_one(selector) if selector else None
    if target is None:
        raise ValueError("html_context_target_missing: selected browser element missing from snapshot")

    # Build the translation input with the authors' unmodified implementation.
    marked = inject_translate_tag(clean(BeautifulSoup(document, "html.parser")), source, "TRAN")
    snippet = extract_translate_tag(marked, "TRAN_0", WINDOW, WINDOW) if marked else None
    if snippet is None:
        raise ValueError("html_context_target_not_found: Joe & Shin found no matching text node")

    # TRAN_0 always denotes the first match, including hidden text. Check ownership
    # on a separate copy. Do not insert this marker into the reference input.
    owners = [target]
    if target.name in ("input", "textarea", "select"):
        if target.get("id"):
            owners.extend(soup.find_all("label", attrs={"for": target["id"]}))
        if enclosing_label := target.find_parent("label"):
            owners.append(enclosing_label)
    marker = "GRAPHAGENT" + uuid4().hex
    for owner in owners:
        for node in owner.find_all(string=True):
            if type(node) is NavigableString and node.strip() and marker not in node:
                node.replace_with(marker + str(node))
    candidates = clean(soup)
    for tag in candidates.find_all():
        value = tag.string
        if value and custom_text_clean(str(value).replace(marker, "")).lower() == source.lower():
            if marker in value:
                return snippet
            break
    raise ValueError("html_context_target_mismatch: TRAN_0 does not identify the selected browser element")


def set_translation_html(history, archive):
    location = history["location"]
    source = history["target"]["source"]
    local_ui = bool(history.get("model_view")) or urlsplit(history["target"]["url"]).hostname in (
        "localhost", "127.0.0.1", "::1"
    )
    ref = location["snapshot"]
    suffix = "view" if local_ui else "raw"
    snapshot = archive / "snapshots" / f"{ref}.{suffix}.html"
    if not snapshot.is_file():
        raise ValueError(f"html_context_snapshot_missing: {snapshot.name} is required")
    document = snapshot.read_text(encoding="utf-8")
    if local_ui:
        # Loopback consent is limited to allowlisted UI. Give both methods this
        # same document root, which the upstream cleaner requires.
        document = "<html><body>" + document + "</body></html>"
    history["nearby_html"] = fragment(document, source, location, local_ui)
    history["translation_html"] = {
        "reference_commit": REFERENCE, "window_chars_per_side": WINDOW,
        "source_snapshot": f"snapshots/{snapshot.name}",
        "input_kind": "wrapped_allowlisted_ui" if local_ui else "raw_dom",
    }
