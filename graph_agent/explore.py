"""Bounded exploration around one CSV key in a fresh Chromium context."""

import json
import os
from collections import Counter
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit

from common import ROOT, digest, dump, save
from translation_html import set_translation_html

SCREEN = (ROOT / "screen.js").read_text(encoding="utf-8")


class ExplorationPending(Exception):
    """The navigation decision will be available when the caller resumes exploration."""


def identity(url, signature):
    u = urlsplit(url)
    query = sorted(
        (k, v)
        for k, v in parse_qsl(u.query)
        if not k.startswith("utm_") and k not in {"_", "timestamp", "cacheBust"}
    )
    return "p-" + digest(dump([u.netloc, u.path, urlencode(query), u.fragment, signature]))[:16]


def changes(before, after, scope):
    old, new = Counter(before["facts"]), Counter(after["facts"])
    prefix = scope + " | "
    local = {
        direction: {k: n for k, n in counts.items() if k.startswith(prefix)}
        for direction, counts in [("added", new - old), ("removed", old - new)]
    }
    return {
        "action_scope": scope,
        "within_scope": local,
        "added": dict(new - old),
        "removed": dict(old - new),
        "url_before": before["url"],
        "url_after": after["url"],
    }


def explore(target, output, ask, limit=3, local_port=None, light_assets=False, compare_option=False):
    from playwright.sync_api import TimeoutError as BrowserTimeout
    from playwright.sync_api import sync_playwright

    libs = Path.home() / ".cache/ms-playwright/libs"
    launch_env = dict(os.environ)
    if libs.is_dir():
        launch_env["LD_LIBRARY_PATH"] = str(libs) + ":" + launch_env.get("LD_LIBRARY_PATH", "")
    snaps = output / "snapshots"
    snaps.mkdir()
    history = {"target": target, "snapshots": {}, "steps": [], "decisions": [], "status": "started"}
    address = urlsplit(target["url"])
    local = address.hostname in ("127.0.0.1", "localhost", "::1")
    entry = target["url"]
    if local_port is not None:
        if not local or not 0 < local_port < 65536:
            raise ValueError("Port override requires a loopback target")
        entry = address._replace(netloc=f"{address.hostname}:{local_port}").geturl()
    script = (ROOT / "local-screen.js").read_text(encoding="utf-8") if local else SCREEN
    history["view_policy"] = "local-ui-v1" if local else "visible-dom-v2"
    if local:
        history.update(entry_url=entry, model_view="allowlisted UI labels and structural tags")
    current = None
    visited = set()

    def photograph(page, name):
        try:
            page.screenshot(path=snaps / name, timeout=5000, animations="disabled")
        except BrowserTimeout:
            history.setdefault("screenshot_timeouts", []).append(name)

    def capture(page, ref=None):
        data = page.evaluate(script, target["source"])
        ref = ref or "s" + str(len(history["snapshots"]))
        history["snapshots"][ref] = {
            "page_id": identity(data["url"], data["signature"]),
            "url": data["url"],
            "title": data["title"],
        }
        (snaps / f"{ref}.raw.html").write_text(data["raw"], encoding="utf-8")
        (snaps / f"{ref}.view.html").write_text(data["html"], encoding="utf-8")
        return ref, data

    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(env=launch_env)
            history["browser"] = "Chromium " + browser.version
            page = browser.new_page(viewport={"width": 1440, "height": 1000}, locale="en-US")
            if light_assets:
                session = page.context.new_cdp_session(page)
                session.send("Network.enable")
                session.send(
                    "Network.setBlockedURLs", {"urls": ["*.woff*", "*.mp4*", "*.webm*", "*.gif*"]}
                )
                history["deferred_assets"] = ["web fonts", "video", "GIF"]
            response = page.goto(entry, wait_until="commit", timeout=90000 if light_assets else 45000)
            if response and response.status >= 400:
                history["http_status"] = response.status
                raise ValueError(f"HTTP {response.status}")
            page.locator("body").wait_for(state="attached", timeout=45000 if light_assets else 15000)
            if light_assets:
                try:
                    page.wait_for_function(
                        "document.body && document.body.innerText.trim().length > 12", timeout=45000
                    )
                except BrowserTimeout:
                    pass
            try:
                page.wait_for_load_state("networkidle", timeout=4000)
            except BrowserTimeout:
                pass
            try:
                page.get_by_text(target["source"], exact=True).first.wait_for(
                    state="visible", timeout=8000
                )
            except BrowserTimeout:
                pass
            if light_assets and "grid" in page.title().lower() and not local:
                headers = page.locator("[role=columnheader]")
                try:
                    headers.first.wait_for(state="attached", timeout=60000)
                except BrowserTimeout:
                    history["grid_search"] = {"mounted_headers": 0}
                else:
                    viewport = page.locator(".ag-body-horizontal-scroll-viewport").first
                    positions = []
                    history["grid_search"] = {
                        "mounted_headers": headers.count(),
                        "scroll_left": positions,
                    }
                    if viewport.count():
                        width, extent = viewport.evaluate("e=>[e.clientWidth,e.scrollWidth]")
                        for x in range(0, min(extent, width * 24), max(1, width)):
                            viewport.evaluate("(e,x)=>e.scrollLeft=x", x)
                            page.wait_for_timeout(250)
                            positions.append(x)
                            if page.get_by_text(target["source"], exact=True).count():
                                break
            current, screen = capture(page)
            refreshes = 0
            while True:
                matches = screen["matches"]
                if len(matches) > 1:
                    history.update(status="ambiguous_target", candidates=matches)
                    break
                if matches:
                    item = matches[0]
                    history.update(
                        location=dict(
                            snapshot=current, page_id=history["snapshots"][current]["page_id"], **item
                        ),
                    )
                    history["decisions"].append(
                        {
                            "reason": screen.get("reason", "unique visible exact match"),
                            "candidates": screen.get("candidates", matches),
                        }
                    )
                    if not item["active"]:
                        history["status"] = "static_evidence"
                        break
                    if item["disabled"]:
                        history["status"] = "target_disabled"
                        break
                if len(history["steps"]) >= limit:
                    history["status"] = "limit_reached"
                    break
                target_action = bool(matches)
                if (
                    compare_option
                    and matches
                    and not history["steps"]
                    and item.get("inline_background")
                ):
                    peers = [
                        c
                        for c in screen["controls"]
                        if c.get("option_group") == item["option_group"]
                        and c["element_id"] != item["element_id"]
                        and not c.get("inline_background")
                    ]
                    if len(peers) == 1 and limit >= 2:
                        item = peers[0]
                        target_action = False
                        history["decisions"].append(
                            {
                                "reason": "Observe the only alternate format before restoring the initially highlighted target",
                                "chosen": item,
                            }
                        )
                if not matches:
                    choices = [
                        c
                        for c in screen["controls"]
                        if not c["disabled"]
                        and not c["editable"]
                        and (history["snapshots"][current]["page_id"], c["element_id"]) not in visited
                    ]
                    if not choices:
                        history["status"] = "target_not_found"
                        break
                    goal = {"site": target["site"], "source": target["source"]} if local else target
                    decision = json.loads(ask("Explore", {"target": goal, "candidates": choices}))
                    history["decisions"].append(decision)
                    if decision.get("element_id") is None:
                        history["status"] = "target_not_found"
                        break
                    item = next((c for c in choices if c["element_id"] == decision["element_id"]), None)
                    if item is None:
                        raise ValueError("Explorer selected an unknown element")
                locator = page.locator(item["selector"])
                # Check that the transient selector still denotes the recorded element.
                latest = page.evaluate(script, target["source"])
                pool = latest["matches"] if target_action else latest["controls"]
                if (not matches and latest["matches"]) or not any(c == item for c in pool):
                    if not history["steps"] and refreshes < 2:
                        refreshes += 1
                        current, screen = capture(page, current)
                        continue
                    history["status"] = "target_changed"
                    break
                action = {"type": "click", "element_id": item["element_id"]}
                if target_action:
                    locator.evaluate("e=>e.scrollIntoView({block:'center',behavior:'instant'})")
                    photograph(page, "before.png")
                if not history["steps"]:
                    current, screen = capture(page, current)
                    candidates = screen["matches"] if target_action else screen["controls"]
                    if item not in candidates:
                        history["status"] = "target_changed"
                        break
                    if matches:
                        history["location"]["page_id"] = history["snapshots"][current]["page_id"]
                pages_before = list(page.context.pages)
                if item["editable"]:
                    action.update(type="text", value="Example")
                    locator.fill(action["value"], timeout=5000)
                else:
                    locator.click(timeout=20000 if light_assets else 5000)
                if len(page.context.pages) > len(pages_before):
                    page = page.context.pages[-1]
                    page.wait_for_load_state("domcontentloaded", timeout=10000)
                page.mouse.move(0, 0)
                page.wait_for_timeout(350)
                try:
                    page.wait_for_load_state("networkidle", timeout=3000)
                except BrowserTimeout:
                    pass
                following, result = capture(page)
                delta = changes(screen, result, item["scope"])
                history["steps"].append(
                    {"before": current, "action": action, "after": following, "changes": delta}
                )
                visited.add((history["snapshots"][current]["page_id"], item["element_id"]))
                current, screen = following, result
                if target_action:
                    photograph(page, "after.png")
                    local = delta["within_scope"]
                    panel_changed = any(
                        " | panel | " in fact
                        for direction in ("added", "removed")
                        for fact in delta[direction]
                    )
                    evidence = (
                        delta["url_before"] != delta["url_after"]
                        or panel_changed
                        or local["added"]
                        or local["removed"]
                    )
                    history["status"] = "observed_change" if evidence else "no_visible_change"
                    break
    except ExplorationPending:
        history["status"] = "awaiting_navigation"
        raise
    except Exception as exc:  # noqa: BLE001 - preserve the last observed screen on driver or model failure
        from models import safe_error

        history.update(status="reproduction_failed", error=safe_error(exc))
    finally:
        if current is not None:
            history["steps"].append(
                {"before": current, "action": {"type": "stop", "element_id": 0}, "after": current}
            )
        if history["status"] in ("static_evidence", "observed_change"):
            try:
                set_translation_html(history, output)
            except (OSError, ValueError) as exc:
                history.update(status="html_context_unavailable", error=str(exc))
        save(output / "history.json", history)
    return history
