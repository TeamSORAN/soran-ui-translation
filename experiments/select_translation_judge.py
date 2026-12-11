"""같은 설문 후보를 블라인드로 채점하고 11명 평균과의 MAE로 평가자를 비교한다."""

import argparse
from collections import Counter, defaultdict
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import closing
import csv
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
from statistics import mean
import sys
import tempfile
import time
from urllib.parse import urlsplit

from survey_dom import BENCHMARK, ROOT, survey_messages

DEFAULT_PROMPTS = BENCHMARK / "benchmark/prompts.jsonl"
DEFAULT_RATINGS = ROOT / "experiments/data/survey-11/responses.csv"


def human_means(path):
    """실제 표시한 선지의 점수를 그 번역을 낸 모든 방식에 한 번씩 반영한다."""
    votes = defaultdict(dict)
    candidates = {}
    questions = {}
    people = set()
    displayed = set()
    with path.open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            person = row["익명 참가자"]
            people.add(person)
            question = int(row["문항 ID"])
            identity = (row["사이트"], row["영어 원문"])
            if questions.setdefault(question, identity) != identity:
                raise ValueError(f"문항 원문 또는 사이트 불일치: {question}")
            text = row["한국어 번역 후보"]
            score = int(row["평점(1~5)"])
            if not person or not text or not 1 <= score <= 5:
                raise ValueError("참가자, 번역 또는 점수가 유효하지 않습니다.")
            candidate = f"{question}-" + sha256(text.encode()).hexdigest()[:16]
            if (person, candidate) in displayed:
                raise ValueError(f"동일 참가자의 중복 응답: {question}")
            displayed.add((person, candidate))
            for method in row["해당 번역 방식(원본 표기)"].split(" / "):
                item = (question, method)
                if candidates.setdefault(item, (candidate, text)) != (candidate, text):
                    raise ValueError(f"문항·방식의 후보가 일치하지 않습니다: {item}")
                if person in votes[item]:
                    raise ValueError(f"동일 참가자의 중복 평점: {item}")
                votes[item][person] = score

    method_counts = Counter(q for q, _ in votes)
    if (len(people) != 11 or set(Counter(p for p, _ in displayed).values()) != {92}
            or len(method_counts) != 30 or set(method_counts.values()) != {5}
            or any(set(group) != people for group in votes.values())):
        raise ValueError("30문항 × 5가지 방식에 대해 같은 11명의 평점이 필요합니다.")
    return [
        dict(question=q, site=questions[q][0], source=questions[q][1], method=m, candidate=candidates[q, m][0],
             translation=candidates[q, m][1], n=len(group), human_mean=mean(group.values()))
        for (q, m), group in sorted(votes.items())
    ]


def frozen_prompts(path, items):
    # 채점 문구나 HTML 문맥이 달라진 파일로 같은 실험을 실행하지 않도록 확인한다.
    digest = "0d634d7efa146ccdb07586d6b52942ffda8e0e86cdd701fb55235869e3099b38"
    if sha256(path.read_text(encoding="utf-8").encode("utf-8")).hexdigest() != digest:
        raise ValueError("원래 실험에서 동결한 prompts.jsonl과 체크섬이 다릅니다.")
    prompts = {}
    expected = {item["candidate"]: item["translation"] for item in items}
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            row = json.loads(line)
            key, messages = row["id"], row["messages"]
            if key in prompts or key not in expected or len(messages) != 1:
                raise ValueError(f"중복 또는 예상 밖의 프롬프트: {key}")
            marker = f"== korean Translation of the target string ==\n{expected[key]}\n"
            if messages[0]["role"] != "user" or marker not in messages[0]["content"]:
                raise ValueError(f"프롬프트와 설문 후보가 다릅니다: {key}")
            prompts[key] = messages
    if len(expected) != 92 or set(prompts) != set(expected):
        raise ValueError("설문 후보와 일치하는 92개의 고정 프롬프트가 필요합니다.")
    return prompts


def model_settings(path):
    providers = json.loads(path.read_text(encoding="utf-8"))
    settings = {}
    for provider in providers.values():
        for alias, model in provider["models"].items():
            if alias in settings:
                raise ValueError(f"중복 모델 이름: {alias}")
            settings[alias] = (provider["endpoint"], provider["api_key_env"],
                               {**provider.get("parameters", {}), "model": model})
    return settings


def api_client(url, key_name, max_retries):
    from dotenv import dotenv_values
    from openai import DefaultHttpxClient, OpenAI

    key = (os.environ.get(key_name) or dotenv_values(ROOT / ".env", interpolate=False).get(key_name)
           or dotenv_values(ROOT / "evaluation/.env", interpolate=False).get(key_name))
    if not key:
        raise ValueError(f"{key_name} 키가 필요합니다.")
    endpoint = urlsplit(url)
    if not endpoint.hostname or endpoint.scheme not in ("https", "http"):
        raise ValueError("완전한 Chat Completions 엔드포인트 URL이 필요합니다.")
    return OpenAI(api_key=key, base_url=url, timeout=240, max_retries=max_retries,
                  http_client=DefaultHttpxClient(follow_redirects=False))


class TemporaryAPIError(RuntimeError):
    pass


def final_score(raw):
    # Some models put the requested final "score: N" on the same line as their reason.
    ending = raw.rstrip().removesuffix("```").rstrip().replace("**", "")
    match = re.search(r"\bscore\s*:\s*([1-5])\s*\Z", ending, re.I)
    if not match:
        match = re.search(r"(?:^|\n)\s*([1-5])\s*\Z", ending)
    return int(match[1]) if match else None


def call_api(client, url, payload):
    from openai import APIConnectionError, APIStatusError
    from openai.types.chat import ChatCompletion
    from openai.types.responses import Response

    responses = "input" in payload
    try:
        result = client.post(url, body=payload, cast_to=Response if responses else ChatCompletion)
    except APIStatusError as exc:
        if exc.status_code in (408, 429) or exc.status_code >= 500:
            raise TemporaryAPIError(f"HTTP {exc.status_code}") from None
        raise RuntimeError(f"HTTP {exc.status_code}") from None
    except APIConnectionError as exc:
        raise TemporaryAPIError(f"API 연결 실패 ({type(exc.__cause__).__name__})") from None
    if responses:
        raw = result.output_text or ""
        status = result.status
        completed = status == "completed"
    else:
        choice = result.choices[0]
        raw = choice.message.content or ""
        status = choice.finish_reason
        completed = status == "stop"
    score = final_score(raw) if completed else None
    billing = getattr(result, "billing", None) or {}
    usage = result.usage.model_dump(exclude_none=True) if result.usage else {}
    return score, result.model, raw, (result.id, status, billing.get("deducted_credit"), json.dumps(usage))


def init_ratings(db):
    db.execute("""CREATE TABLE IF NOT EXISTS ratings (
        fingerprint TEXT PRIMARY KEY, judge TEXT, candidate TEXT,
        score INTEGER NOT NULL CHECK(score BETWEEN 1 AND 5), returned_model TEXT, raw TEXT)""")
    db.execute("""CREATE TABLE IF NOT EXISTS judge_calls (
        fingerprint TEXT, judge TEXT, candidate TEXT, response_id TEXT,
        finish_status TEXT, credits TEXT, usage TEXT, score INTEGER, raw TEXT, returned_model TEXT)""")
    if "returned_model" not in {r[1] for r in db.execute("PRAGMA table_info(judge_calls)")}:
        db.execute("ALTER TABLE judge_calls ADD COLUMN returned_model TEXT")


def score_candidates(db, name, settings, prompts, smoke_result=None, workers=1, interval=0,
                     per_candidate_cache=False):
    url, key_name, params = settings
    records, pending = {}, []
    lookup = "SELECT score, returned_model, raw FROM ratings WHERE fingerprint=?"
    for candidate, messages in prompts.items():
        field = "input" if urlsplit(url).path.rstrip("/").endswith("/responses") else "messages"
        payload = {**params, field: messages}
        body = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()
        scope = candidate.encode() + b"\0" if per_candidate_cache else b""
        fingerprint = sha256(scope + url.encode() + b"\0" + body).hexdigest()
        saved = db.execute(lookup, (fingerprint,)).fetchone()
        if saved is None:
            archived = db.execute("""SELECT rowid, returned_model, raw FROM judge_calls
                WHERE fingerprint=? AND finish_status IN ('stop','completed') AND score IS NULL
                ORDER BY rowid""", (fingerprint,))
            for rowid, model, raw in archived:
                score = final_score(raw)
                if score is not None:
                    with db:
                        db.execute("INSERT OR IGNORE INTO ratings VALUES (?, ?, ?, ?, ?, ?)",
                                   (fingerprint, name, candidate, score, model, raw))
                        db.execute("UPDATE judge_calls SET score=? WHERE rowid=?", (score, rowid))
                    saved = db.execute(lookup, (fingerprint,)).fetchone()
                    break
        if saved:
            records[candidate] = (*saved, fingerprint)
        else:
            pending.append((candidate, fingerprint, payload))
        if smoke_result:
            break

    if pending:
        jobs = iter(pending)
        failures = []
        last_call = 0.
        with closing(api_client(url, key_name, max_retries=0 if smoke_result else 2)) as client:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                active = {}
                while True:
                    while len(active) < workers:
                        job = next(jobs, None)
                        if job is None:
                            break
                        candidate, fingerprint, payload = job
                        delay = last_call + interval - time.monotonic()
                        if delay > 0:
                            time.sleep(delay)
                        active[pool.submit(call_api, client, url, payload)] = candidate, fingerprint
                        last_call = time.monotonic()
                    if not active:
                        break
                    done, _ = wait(active, return_when=FIRST_COMPLETED)
                    for future in done:
                        candidate, fingerprint = active.pop(future)
                        try:
                            score, model, raw, usage = future.result()
                        except (TemporaryAPIError, ValueError, KeyError, IndexError) as exc:
                            failures.append(candidate)
                            print(f"{name} {candidate}: {exc}", file=sys.stderr, flush=True)
                            continue
                        with db:
                            db.execute("""INSERT INTO judge_calls
                                (fingerprint,judge,candidate,response_id,finish_status,credits,usage,score,raw,returned_model)
                                VALUES (?,?,?,?,?,?,?,?,?,?)""", (fingerprint, name, candidate, *usage, score, raw, model))
                            if score is not None:
                                db.execute("INSERT OR IGNORE INTO ratings VALUES (?, ?, ?, ?, ?, ?)",
                                           (fingerprint, name, candidate, score, model, raw))
                        if score is None:
                            failures.append(candidate)
                            print(f"{name} {candidate}: 최종 점수 없음 ({usage[1]})", flush=True)
                            continue
                        records[candidate] = (*db.execute(lookup, (fingerprint,)).fetchone(), fingerprint)
                        if not smoke_result and len(records) % 10 == 0:
                            print(f"{name}: {len(records)}/{len(prompts)}", flush=True)
        if failures:
            raise ValueError("점수를 확인하지 못한 후보: " + ", ".join(failures))

    if smoke_result:
        candidate, (score, model, raw, fingerprint) = next(iter(records.items()))
        result = dict(candidate=candidate, endpoint=url, requested_model=params["model"], returned_model=model,
                      score=score, response=raw, parameters=params, fingerprint=fingerprint)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=smoke_result.parent,
                                         delete=False) as stream:
            json.dump(result, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        Path(stream.name).replace(smoke_result)
        print(json.dumps({**result, "cached": not pending}, ensure_ascii=False))
    return records


def export_ratings(out, name, settings, items, audit, records):
    by_candidate = defaultdict(list)
    for item in items:
        by_candidate[item["candidate"]].append(item)
    modes = {row["question"]: row["mode"] for row in audit}
    url, _, params = settings
    rows = []
    comparisons = []
    for candidate, group in by_candidate.items():
        item = group[0]
        score, model, raw, fingerprint = records[candidate]
        rows.append(dict(question=item["question"], site=item["site"], source=item["source"],
                         candidate=candidate, translation=item["translation"],
                         methods=" / ".join(i["method"] for i in group), method_count=len(group),
                         context=modes.get(item["question"], "before_only"), n=item["n"],
                         human_mean=item["human_mean"], score=score, absolute_error=abs(score-item["human_mean"]),
                         returned_model=model, endpoint=url, parameters=json.dumps(params, sort_keys=True),
                         response=raw.strip(), fingerprint=fingerprint))
        for method_item in group:
            comparisons.append({**method_item, "score": score,
                                "absolute_error": abs(score - method_item["human_mean"])})
    filename = re.sub(r"[^\w.-]", "_", name)
    write_csv(out / f"ratings-{filename}.csv", rows[0].keys(), rows)
    write_csv(out / f"comparisons-{filename}.csv", comparisons[0].keys(), comparisons)


def judge_mae(items, scores):
    # 한 후보가 여러 방식에 대응하면 각 방식 행에서 같은 LLM 점수를 사용한다.
    return mean(abs(scores[item["candidate"]] - item["human_mean"]) for item in items)


def write_csv(path, fields, rows):
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8-sig", newline="",
                                     dir=path.parent, delete=False) as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    Path(stream.name).replace(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("ratings", type=Path, nargs="?", default=DEFAULT_RATINGS)
    parser.add_argument("prompts", type=Path, nargs="?", default=DEFAULT_PROMPTS)
    parser.add_argument("--context", choices=["conditional", "static"], default="conditional")
    parser.add_argument("--config", type=Path, default=BENCHMARK / "providers.json")
    parser.add_argument("--models", nargs="+", help="설정 파일에 등록한 모델 이름")
    parser.add_argument("--baze-models", nargs="+", help="BAZE 카탈로그에서 선택한 모델 ID")
    parser.add_argument("--model", help="단일 모델 ID 직접 지정")
    parser.add_argument("--endpoint", help="단일 모델의 전체 Chat Completions URL")
    parser.add_argument("--api-key-env", help="단일 모델의 키를 읽을 환경변수 이름")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--workers", type=int, default=1, help="동시 채점 요청 수")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--show-prompt", action="store_true")
    mode.add_argument("--prepare-only", action="store_true")
    mode.add_argument("--smoke", action="store_true", help="첫 후보 한 건만 호출 또는 캐시에서 확인")
    args = parser.parse_args()
    if args.workers < 1:
        parser.error("--workers는 1 이상이어야 합니다.")
    settings = model_settings(args.config)
    if (args.models or args.baze_models) and args.model:
        parser.error("--models와 --model은 함께 쓸 수 없습니다.")
    if args.model and args.model not in settings:
        if not (args.endpoint and args.api_key_env):
            parser.error("새 모델을 직접 지정할 때는 --endpoint와 --api-key-env가 필요합니다.")
        settings[args.model] = (args.endpoint, args.api_key_env, {"model": args.model})
    names = args.models or list(settings)
    if args.baze_models:
        if args.endpoint or args.api_key_env:
            parser.error("--baze-models는 공식 게이트웨이와 BAZE_API_KEY를 사용합니다.")
        catalog = json.loads((BENCHMARK / "baze-catalog.json").read_text(encoding="utf-8"))
        llms = {m["id"]: m for m in catalog["models"] if m["type"] == "llm"}
        names = list(args.models or [])
        for model in args.baze_models:
            if model not in llms:
                parser.error(f"BAZE LLM 목록에서 찾을 수 없습니다: {model}")
            paths = llms[model]["endpoints"]
            route = next((p for p in ("/v1/gateway/chat/completions/", "/v1/gateway/responses/") if p in paths), None)
            if not route:
                parser.error(f"지원되는 BAZE 채점 경로가 없습니다: {model}")
            alias = "baze/" + model
            settings[alias] = ("https://factchat-cloud.mindlogic.ai" + route, "BAZE_API_KEY", {"model": model})
            names.append(alias)
    if args.model:
        names = [args.model]
    elif args.smoke and not args.models and not args.baze_models:
        names = ["k-exaone_v2.5"]
    if not names or any(n not in settings for n in names):
        parser.error("모델 이름을 확인하세요: " + ", ".join(settings))
    if args.endpoint or args.api_key_env or args.smoke:
        if len(names) != 1:
            parser.error("단일 모델을 지정하세요.")
        url, key, params = settings[names[0]]
        settings[names[0]] = (args.endpoint or url, args.api_key_env or key, params)

    items = human_means(args.ratings)
    prompts = frozen_prompts(args.prompts, items)
    audit = []
    if args.context == "conditional":
        prompts, audit = survey_messages(items, prompts)
    if args.show_prompt:
        print(next(iter(prompts.values()))[0]["content"])
        return 0
    args.out = args.out or ROOT / "judge-results" / args.context
    args.out.mkdir(parents=True, exist_ok=True)
    write_csv(args.out / "human_means.csv", items[0].keys(), items)
    if audit:
        write_csv(args.out / "context-audit.csv", audit[0].keys(), audit)
    if args.prepare_only:
        print(f"{len(items)}개 사람 평균, {len(prompts)}개 고유 채점 요청 확인")
        if audit:
            print(dict(Counter(r["mode"] for r in audit)))
        return 0

    ranking = []
    incomplete = []
    with closing(sqlite3.connect(args.out / "ratings.sqlite", timeout=30)) as db:
        init_ratings(db)
        for name in dict.fromkeys(names):
            try:
                smoke_result = args.out / "smoke-result.json" if args.smoke else None
                interval = 1.2 if urlsplit(settings[name][0]).hostname == "api.exaone.ai" else 0
                if name.startswith("baze/"):
                    interval = 0.55
                records = score_candidates(db, name, settings[name], prompts, smoke_result, args.workers, interval)
            except (RuntimeError, ValueError, KeyError, IndexError) as exc:
                print(f"{name}: {exc} (완료된 요청은 저장됨)", file=sys.stderr)
                incomplete.append(name)
                continue
            if not args.smoke:
                export_ratings(args.out, name, settings[name], items, audit, records)
                scores = {candidate: row[0] for candidate, row in records.items()}
                ranking.append(dict(model=name, scored=len(scores), mae=judge_mae(items, scores)))
    if args.smoke:
        return int(bool(incomplete))
    ranking.sort(key=lambda row: row["mae"])
    write_csv(args.out / "ranking.csv", ["model", "scored", "mae"], ranking)
    if ranking:
        best = ranking[0]["mae"]
        winners = [row["model"] for row in ranking if row["mae"] == best]
        print(f"완주 모델 중 최저 MAE: {', '.join(winners)} ({best:.6f})")
    return int(bool(incomplete))


if __name__ == "__main__":
    sys.exit(main())
