"""CSV 전체를 번역하거나 한 항목 또는 저장한 탐색 이력을 실행합니다."""

import argparse
import csv
from datetime import UTC, datetime
from os.path import relpath
from pathlib import Path
from time import monotonic
from urllib.parse import urlsplit

from build import FunctionCache, build, translation_input
from common import CSV_FIELDS, ROOT, dump, read, read_targets, save, select
from models import Sol, messages, resolve_llm_config, safe_error


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path, nargs="?", help="입력 CSV (기본값 targets.csv)")
    parser.add_argument("--csv", type=Path, help="입력 CSV 경로")
    parser.add_argument("--site", help="한 항목만 실행할 사이트명")
    parser.add_argument("--source", help="한 항목만 실행할 원문")
    parser.add_argument("--history", type=Path, help="Saved history.json with adjacent snapshots/")
    parser.add_argument(
        "--recorded", type=Path, help="Replay exact prompts against archived successful calls.json"
    )
    parser.add_argument("--output", type=Path)
    parser.add_argument("--limit", type=int, default=3)
    parser.add_argument(
        "--local-port", type=int, help="Verified mirror port for the same loopback app and path"
    )
    parser.add_argument(
        "--light-assets", action="store_true", help="Skip web fonts and video on slow public pages"
    )
    parser.add_argument(
        "--compare-option",
        action="store_true",
        help="Toggle the single sibling of a highlighted display option first",
    )
    parser.add_argument("--provider", help="LLM provider preset (openai | exaone | baze | codex)")
    parser.add_argument("--model", help="Override LLM model id")
    parser.add_argument("--reasoning-effort", help="Override reasoning effort (low | medium | high | max | none)")
    args = parser.parse_args(argv)
    if args.limit < 0 or args.recorded and not args.history:
        parser.error("Use --limit >= 0 and supply --history for recorded replay")
    if args.file and args.csv:
        parser.error("CSV 경로는 한 번만 지정하세요.")
    if args.history and (args.file or args.csv or args.site or args.source):
        parser.error("저장 이력과 CSV 대상을 동시에 지정할 수 없습니다.")
    single = args.site is not None or args.source is not None
    if args.local_port is not None and not single:
        parser.error("--local-port는 --site 또는 --source로 한 항목을 선택한 경우에 사용하세요.")
    target = None
    if not args.history:
        try:
            rows = read_targets(args.file or args.csv or ROOT / "targets.csv")
            if single:
                target = select(rows, args.site or "OpenResume", args.source or "Add Job")
        except (OSError, ValueError, csv.Error) as exc:
            parser.error(str(exc))
    stamp = datetime.now(UTC)
    output = (args.output or ROOT / "runs" / stamp.strftime("%Y%m%dT%H%M%S%fZ")).resolve()
    output.mkdir(parents=True, exist_ok=False)
    if args.history or single:
        result = run_key(args, output, target)
        print(dump(result))
        return int(result["status"] != "complete")
    return run_batch(args, output, rows)


def run_key(args, output, target):
    config = resolve_llm_config(
        provider=getattr(args, "provider", None),
        model=getattr(args, "model", None),
        reasoning_effort=getattr(args, "reasoning_effort", None),
    )
    client = Sol(output, config=config)
    recorded_count = 0
    cache_dir = ROOT / "cache"
    cache_dir.mkdir(exist_ok=True)
    cache = FunctionCache(":memory:" if args.recorded else cache_dir / "functions.sqlite3")
    records = read(args.recorded) if args.recorded else []
    recorded_context = None
    active_model = client.model
    if args.recorded:
        hits = args.recorded.with_name("function-cache-hits.json")
        if hits.exists():
            records.extend(read(hits))
        original_summary = args.recorded.with_name("summary.json")
        if original_summary.exists():
            orig = read(original_summary)
            recorded_context = orig.get("translation_html")
            active_model = orig.get("requested_model") or active_model

    def ask(kind, data):
        nonlocal recorded_count
        if not args.recorded:
            return client.ask(kind, data)
        prompt = [list(pair) for pair in messages(kind, data)]
        for record in records:
            if record["stage"] == kind and record["messages"] == prompt and "answer" in record:
                recorded_count += 1
                return record["answer"]
        raise ValueError(f"No archived response for exact {kind} prompt")

    start = monotonic()
    summary = {
        "started_at": datetime.now(UTC).isoformat(),
        "requested_model": active_model,
        "provider": config.provider,
        "output": str(output.resolve()),
        "browser": "saved history" if args.history else "live Chromium",
        "analysis": "recorded replay" if args.recorded else client.analysis_label,
    }
    success = False
    try:
        if args.history:
            history = read(args.history)
            archive = args.history.resolve().parent
        else:
            from explore import explore

            for key, field in CSV_FIELDS.items():
                if not target[key]:
                    raise ValueError(f"빈 필수 열: {field}")
            address = urlsplit(target["url"])
            if address.scheme not in ("http", "https") or not address.hostname:
                raise ValueError("검수 주소에 http 또는 https 웹 주소가 필요합니다.")
            archive = output
            history = explore(
                target, output, ask, args.limit, args.local_port, args.light_assets, args.compare_option
            )
        summary.update(history=str(archive / "history.json"), exploration=history["status"])
        if not history["steps"]:
            raise ValueError(history.get("error", history["status"]))

        def html(ref):
            return (archive / "snapshots" / f"{ref}.view.html").read_text(encoding="utf-8")

        graph = build(history, html, ask, cache, model=active_model)
        save(output / "graph.json", graph)
        if history["status"] not in ("observed_change", "static_evidence"):
            raise ValueError(history.get("error", history["status"]))
        if args.history and (not args.recorded or recorded_context) and "translation_html" not in history:
            from translation_html import set_translation_html

            set_translation_html(history, archive)
        if "translation_html" in history:
            summary["translation_html"] = history["translation_html"]
        data = translation_input(history, graph)
        save(output / "translation-input.json", messages("Translate", data))
        translation = ask("Translate", data)
        unchanged = translation == history["target"]["source"]
        if not unchanged and not any("가" <= ch <= "힣" for ch in translation):
            raise ValueError("Translation has no Korean syllables")
        save(
            output / "translation.json",
            {"source": history["target"]["source"], "korean": translation, "mode": summary["analysis"]},
        )
        summary["korean"] = translation
        summary["source_retained"] = unchanged
        success = True
    except Exception as exc:  # noqa: BLE001 - CLI boundary records failure and returns a nonzero exit code
        summary["error"] = safe_error(exc)
    finally:
        cache.db.close()
        usage = [call["usage"] for call in client.calls if call.get("usage")]
        if not args.recorded:
            save(output / "calls.json", client.calls)
        if cache.reused:
            save(output / "function-cache-hits.json", cache.reused)
        summary.update(
            status="complete" if success else "incomplete",
            seconds=round(monotonic() - start, 3),
            catalog_id=client.lookup,
            returned_models=sorted({e["model"] for e in client.calls if e.get("model")}),
            llm_attempts=sum(e["attempted"] for e in client.calls),
            llm_successes=sum("answer" in e for e in client.calls),
            function_cache_hits=cache.hits,
            recorded_responses=recorded_count,
            usage_records=len(usage),
            usage_complete=len(usage) == sum(e["attempted"] for e in client.calls),
            tokens={
                k: sum(u[k] for u in usage) for k in ("input_tokens", "output_tokens", "total_tokens")
            },
            cached_input_tokens=sum(
                u.get("input_token_details", {}).get("cache_read", 0) for u in usage
            ),
        )
        portable_summary = {**summary, "output": "."}
        if "history" in summary:
            portable_summary["history"] = relpath(summary["history"], output)
        save(output / "summary.json", portable_summary)
    return summary


def run_batch(args, output, rows):
    start = monotonic()
    totals = {
        "rows": len(rows), "complete": 0, "incomplete": 0, "source_retained": 0,
        "llm_attempts": 0, "llm_successes": 0, "function_cache_hits": 0,
        "usage_complete": True, "tokens": {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0},
    }
    fields = ["번호", *CSV_FIELDS.values(), "상태", "한국어 번역", "실패 사유", "총 API 토큰", "결과 폴더"]
    with (output / "results.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for number, target in enumerate(rows, 1):
            folder = output / f"{number:03d}"
            folder.mkdir()
            result = run_key(args, folder, target)
            status = result["status"]
            totals[status] += 1
            totals["source_retained"] += int(result.get("source_retained", False))
            for key in ("llm_attempts", "llm_successes", "function_cache_hits"):
                totals[key] += result[key]
            totals["usage_complete"] &= result["usage_complete"]
            for key, value in result["tokens"].items():
                totals["tokens"][key] += value
            writer.writerow({
                "번호": number, **{field: target[key] for key, field in CSV_FIELDS.items()},
                "상태": status, "한국어 번역": result.get("korean", ""),
                "실패 사유": result.get("error", ""), "총 API 토큰": result["tokens"]["total_tokens"],
                "결과 폴더": folder.name,
            })
            stream.flush()
            print(f"[{number}/{len(rows)}] {target['site']} · {target['source']} — {status}", flush=True)
    totals["seconds"] = round(monotonic() - start, 3)
    save(output / "summary.json", totals)
    print(dump(totals))
    print(output / "results.csv")
    return int(totals["incomplete"] > 0)


if __name__ == "__main__":
    raise SystemExit(main())
