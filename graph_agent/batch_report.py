"""Audit the 30 browser experiments and write their results in original CSV order."""

import csv
from collections import Counter
from os.path import relpath
from pathlib import Path

from common import ROOT, read, save

OUT = ROOT / "batch30"
KEYS = ("input_tokens", "output_tokens", "total_tokens", "calls", "missing_usage")


def measure(events):
    reported = [e["usage"] for e in events if e.get("usage")]
    return {
        **{k: sum(u[k] for u in reported) for k in KEYS[:3]},
        "calls": sum(e["attempted"] for e in events),
        "missing_usage": sum(e["attempted"] and not e.get("usage") for e in events),
    }


def add(rows):
    return {k: sum(row[k] for row in rows) for k in KEYS}


def explain(h, s):
    m = s.get("error", h["status"]).splitlines()[0]
    if "CONNECTION_REFUSED" in m:
        return "검수 포트에서 연결 거부"
    if m.startswith("HTTP "):
        return "검수 주소가 " + m + " 반환"
    if h["status"] == "ambiguous_target":
        return f"후보 {len(h['candidates'])}개 중 대상 확정 실패"
    if h["status"] == "target_not_found":
        return "수집한 화면에서 원문 미발견"
    if h["status"] == "no_visible_change":
        return "조작 후 기능을 특정할 변화 미확인"
    if h["status"] == "target_changed":
        return "조작 직전 요소가 달라져 식별 실패"
    if "Timeout" in m:
        return m.split(":")[0] + " 대기 시간 초과"
    return m


def main():
    with (ROOT / "targets.csv").open(encoding="utf-8-sig") as f:
        targets = list(csv.DictReader(f))
    rows = []
    md = [
        "# 웹 UI 번역 30개 실행 결과",
        "",
        "토큰에는 같은 항목의 재시도도 포함한다. 근거 링크는 실제 이력으로 연결된다.",
        "",
        "| 번호 | 사이트 | 원문 | 결과 또는 실패 이유 | 그래프 | 이력 | API 토큰 |",
        "|---:|---|---|---|---|---|---:|",
    ]
    for i, t in enumerate(targets, 1):
        root = OUT / f"{i:02}"
        root.mkdir(exist_ok=True)
        paths = (
            [ROOT / "examples/openresume/summary.json"]
            if i == 28
            else sorted(root.glob("*/summary.json"), key=lambda p: read(p)["started_at"])
        )
        assert paths, (i, "missing attempt")
        attempts = []
        for p in paths:
            d = p.parent
            s = read(p)
            hp = Path(s["history"])
            if not hp.is_absolute():
                hp = (ROOT.parent if hp.parts[0] == ROOT.name else d) / hp
            h = read(hp)
            assert (h["target"]["source"], h["target"]["url"]) == (t["원문"], t["검수 주소"])
            logs = read(d / "calls.json")
            assert all(e.get("model") == "gpt-6.2-sol" for e in logs if e.get("usage"))
            tokens = measure(logs)
            assert all(s["tokens"][k] == tokens[k] for k in KEYS[:3])
            ok = s["status"] == "complete"
            if ok:
                assert (
                    read(d / "translation.json")["korean"] == s["korean"]
                    and (d / "translation-input.json").exists()
                )
                g = read(d / "graph.json")
                assert g["pages"] and h["steps"][-1]["action"] == {"type": "stop", "element_id": 0}
            attempts.append(
                dict(
                    directory=relpath(d, OUT),
                    history=relpath(hp, OUT),
                    status=s["status"],
                    korean=s.get("korean", ""),
                    reason="" if ok else explain(h, s),
                    browser=s["browser"],
                    exploration=h["status"],
                    seconds=s["seconds"],
                    cache_hits=s["function_cache_hits"],
                    **tokens,
                )
            )
        a = next((a for a in reversed(attempts) if a["status"] == "complete"), attempts[-1])
        d = OUT / a["directory"]
        korean = a["korean"]
        status = ("원문 유지" if korean == t["원문"] else "번역 완료") if korean else "재현 실패"
        row = dict(
            number=i,
            site=t["사이트"],
            source=t["원문"],
            review_url=t["검수 주소"],
            status=status,
            korean=korean,
            reason=a["reason"],
            history=a["history"],
            attempts=len(attempts),
            graph=relpath(d / "graph.json", OUT) if (d / "graph.json").exists() else "",
            translation=relpath(d / "translation.json", OUT) if korean else "",
            prompt=relpath(d / "translation-input.json", OUT) if korean else "",
            cache_hits=sum(a["cache_hits"] for a in attempts),
            **add(attempts),
        )
        rows.append(row)
        save(root / "result.json", {**row, "attempts_detail": attempts})
        v = f"[{korean}]({row['translation']})" if korean else a["reason"]
        if status == "원문 유지":
            v += " (원문 유지)"
        g = f"[{'그래프' if korean else '부분 그래프'}]({row['graph']})" if row["graph"] else "—"
        md.append(
            f"| {i} | {row['site']} | {row['source']} | {v} | {g} | [근거]({a['history']}) | {row['total_tokens']:,} |"
        )
    assert len(rows) == 30
    with (OUT / "results.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=rows[0])
        w.writeheader()
        w.writerows(rows)
    pilot = measure(read(ROOT / "runs/first-live/calls.json"))
    cohort = add(rows)
    totals = dict(
        outcomes=dict(Counter(r["status"] for r in rows)),
        new_29=add([r for r in rows if r["number"] != 28]),
        cohort_30=cohort,
        prior_pilot=pilot,
        lifetime=add([cohort, pilot]),
    )
    save(OUT / "usage.json", totals)
    md += [
        "",
        "## Sol API 사용량",
        "",
        "| 범위 | 호출 | 입력 | 출력 | 총 토큰 | usage 미반환 |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for label, k in [
        ("이번 29개", "new_29"),
        ("30개 및 재시도", "cohort_30"),
        ("이전 개발 파일럿 포함 누적", "lifetime"),
    ]:
        u = totals[k]
        md.append(
            f"| {label} | {u['calls']} | {u['input_tokens']:,} | {u['output_tokens']:,} | {u['total_tokens']:,} | {u['missing_usage']} |"
        )
    md += [
        "",
        "토큰은 API가 실제 반환한 usage의 합이다. 고정 응답 재생은 0토큰이다. 일부 실패는 그래프 구축 전에 발생했다.",
        "",
        "[항목별 CSV](results.csv) · [사용량 JSON](usage.json)",
    ]
    md += [
        "",
        "## 관찰 범위",
        "",
        "- 로컬 Gitea 3건은 CSV의 18609 포트가 연결을 거부했다. 같은 연구 저장소의 18963 포트에서 같은 경로를 열었다. 모델 입력에는 허용한 UI 라벨과 구조만 포함했다.",
        "- Branches와 chart-column은 해당 키의 실제 브라우저 캡처에서 경로와 제목을 다시 대조했다. 최종 분석은 저장 이력을 사용했으며, 이 정적 문구에 대한 클릭은 0회다.",
        "- Traffic은 사이드바 분류명과 대시보드 카드 제목이 동시에 일치했다. CSV의 세 입력 필드로 원래 의도한 위치를 특정할 수 없었다.",
        "- 각 번호의 result.json에는 선택한 결과뿐 아니라 시도별 종료 이유와 토큰도 있다. API 반환 문구를 그대로 표시하며 원문과 동일한 출력은 별도로 표기했다.",
    ]
    (OUT / "README.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print(totals)


if __name__ == "__main__":
    main()
