"""Submit, resume and collect Google Batch API jobs for the conditional survey."""
import argparse
from hashlib import sha256
import json
import re
import time
from urllib.error import HTTPError
from urllib.request import Request, build_opener, HTTPRedirectHandler

from dotenv import dotenv_values
import select_translation_judge as judge

BASE = "https://generativelanguage.googleapis.com/v1beta/"
OUT = judge.ROOT / "judge-results/conditional"
MODELS = ["gemini-4-hydrogen", "gemini-3.8-flash", "gemini-4-neon"]


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def google(path, payload=None):
    key = dotenv_values(judge.ROOT / ".env", interpolate=False)["GEMINI_API_KEY"]
    data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode()
    req = Request(BASE + path, data=data, headers={"x-goog-api-key": key, "Content-Type": "application/json"})
    try:
        with build_opener(NoRedirect).open(req, timeout=120) as response:
            return json.load(response)
    except HTTPError as exc:
        message = exc.read().decode(errors="replace").replace(key, "[redacted]")
        raise RuntimeError(f"Google API HTTP {exc.code}: {message[:800]}") from None


def save(path, value):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def digest(value):
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def collect(job, operation):
    result = operation.get("response", {})
    output = result.get("output", result)["inlinedResponses"]
    rows = output["inlinedResponses"] if isinstance(output, dict) else output
    keys = job["candidates"]
    if len(rows) != len(keys):
        raise ValueError("Batch response count differs from request count")
    answers = {}
    for key, row in zip(keys, rows):
        if row.get("metadata", {}).get("key", key) != key:
            raise ValueError(f"Batch candidate identity mismatch: {key}")
        response = row.get("response", {})
        candidate = (response.get("candidates") or [{}])[0]
        parts = candidate.get("content", {}).get("parts", [])
        raw = "".join(p.get("text", "") for p in parts if not p.get("thought"))
        finish = candidate.get("finishReason")
        answers[key] = dict(score=judge.final_score(raw) if finish == "STOP" else None,
                            raw=raw, finish=finish, model=response.get("modelVersion"),
                            usage=response.get("usageMetadata", {}), error=row.get("error"))
    return answers


def run(action, model, items, prompts, audit):
    endpoint = f"models/{model}:batchGenerateContent"
    requests = {k: {"request": {"contents": [{"role": m["role"], "parts": [{"text": m["content"]}]}
                                              for m in msgs]}, "metadata": {"key": k}}
                for k, msgs in prompts.items()}
    source_hash = digest([endpoint, requests])
    folder = OUT / "gemini-batch" / model
    folder.mkdir(parents=True, exist_ok=True)
    records = {}
    paths = sorted(folder.glob("job-*.json"))
    active = False
    for path in paths:
        job = json.loads(path.read_text(encoding="utf-8"))
        if job["source_hash"] != source_hash:
            raise ValueError("Survey prompts differ from the submitted batch")
        if "answers" not in job and action == "poll":
            if not re.fullmatch(r"batches/[A-Za-z0-9_-]+", job["name"]):
                raise ValueError("Invalid batch identifier")
            op = google(job["name"])
            job["state"] = op.get("metadata", {}).get("state")
            if op.get("error") or job["state"] in {"BATCH_STATE_FAILED", "BATCH_STATE_CANCELLED", "BATCH_STATE_EXPIRED"}:
                job.update(error=op.get("error", job["state"]), answers={})
            elif op.get("done"):
                job["answers"] = collect(job, op)
            save(path, job)
        print(model, job["name"], job.get("state"), job.get("error", ""), flush=True)
        if "answers" not in job:
            active = True
        for k, ans in job.get("answers", {}).items():
            if ans["score"] is not None:
                records[k] = ans["score"], ans["model"], ans["raw"], digest([BASE + endpoint, requests[k]])
    missing = [k for k in requests if k not in records]
    if not missing:
        settings = (BASE + endpoint, "GEMINI_API_KEY", {"model": model})
        judge.export_ratings(OUT, "google/" + model, settings, items, audit, records)
        mae = judge.judge_mae(items, {k: r[0] for k, r in records.items()})
        print(model, len(records), "MAE", mae, flush=True)
    elif not active and action == "submit":
        round_number = len(paths) + 1
        label = f"survey-{model}-{source_hash[:10]}-{round_number}"
        op = google(endpoint, {"batch": {"displayName": label, "inputConfig": {
            "requests": {"requests": [requests[k] for k in missing]}}}})
        job = dict(name=op["name"], source_hash=source_hash, display_name=label, candidates=missing,
                   state=op.get("metadata", {}).get("state"))
        save(folder / f"job-{round_number:03}.json", job)
        print(model, job["name"], "submitted", len(missing), flush=True)
        active = True
    elif missing and not active:
        raise RuntimeError(f"{model}: {len(missing)} candidates still need a score; use submit to retry them")
    return active


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["submit", "poll", "watch"])
    parser.add_argument("model", choices=MODELS)
    args = parser.parse_args()
    items = judge.human_means(judge.DEFAULT_RATINGS)
    prompts, audit = judge.survey_messages(items, judge.frozen_prompts(judge.DEFAULT_PROMPTS, items))
    if args.action == "watch":
        while run("poll", args.model, items, prompts, audit):
            time.sleep(55)
    else:
        run(args.action, args.model, items, prompts, audit)
