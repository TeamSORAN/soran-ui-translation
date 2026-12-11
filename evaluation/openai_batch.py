"""Persistent, item-scoped requests for OpenAI Responses batches."""

from hashlib import sha256
from io import BytesIO
import json
import re
import time
from uuid import uuid4

ENDPOINT = "/v1/responses"
MODEL = "gpt-6.2-sol"
EFFORT = "low"
MAX_BYTES = 190_000_000
MAX_REQUESTS = 50_000
TERMINAL = {"completed", "expired", "cancelled", "failed"}


def response_text(record):
    response = record.get("response") or {}
    body = response.get("body") or {}
    if record.get("error") or response.get("status_code") != 200 or body.get("status") != "completed":
        raise ValueError(str(record.get("error") or body.get("error") or body.get("incomplete_details")
                             or response.get("status_code") or "missing response")[:500])
    if not re.fullmatch(re.escape(MODEL) + r"(?:-\d{4}-\d{2}-\d{2})?", body.get("model") or ""):
        raise ValueError(f"Unexpected response model {body.get('model')}")
    text = "".join(part["text"] for out in body.get("output", []) if out.get("type") == "message"
                   for part in out.get("content", []) if part.get("type") == "output_text").strip()
    if not text:
        raise ValueError("Empty output_text")
    return text


class BatchQueue:
    def __init__(self, db, client, batch_size=MAX_REQUESTS):
        self.db = db
        self.client = client
        if not 1 <= batch_size <= MAX_REQUESTS:
            raise ValueError(f"batch_size must be between 1 and {MAX_REQUESTS}")
        self.batch_size = batch_size
        db.executescript("""
            CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY, input_file TEXT, remote_id TEXT, status TEXT, detail TEXT);
            CREATE TABLE IF NOT EXISTS requests (
                id TEXT PRIMARY KEY, item TEXT, stage TEXT, line TEXT, job TEXT, answer TEXT, error TEXT);
            CREATE TABLE IF NOT EXISTS results (
                job TEXT, id TEXT, raw TEXT, PRIMARY KEY(job,id));
        """)
        self.pending = set()

    def request(self, item, stage, messages):
        body = dict(model=MODEL, reasoning={"effort": EFFORT}, input=messages, store=False)
        key = sha256(json.dumps([item, stage, body], sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        row = self.db.execute("SELECT answer,error FROM requests WHERE id=?", (key,)).fetchone()
        if row:
            answer, error = row
            if error:
                raise ValueError(f"{stage} batch request {key}: {error}")
            if answer is not None:
                if stage == "Explore":
                    candidates = json.loads(messages[-1]["content"])["candidates"]
                    try:
                        chosen = json.loads(answer)["element_id"]
                        if chosen is not None and not any(c["element_id"] == chosen for c in candidates):
                            raise ValueError("unknown navigation element")
                    except (ValueError, TypeError, KeyError) as exc:
                        with self.db:
                            self.db.execute("UPDATE requests SET error=? WHERE id=?", (str(exc), key))
                        raise ValueError(f"Invalid Explore batch response {key}") from exc
                return answer
        else:
            line = json.dumps(dict(custom_id=key, method="POST", url=ENDPOINT, body=body), ensure_ascii=False)
            if len(line.encode()) + 1 > MAX_BYTES:
                raise ValueError(f"{stage} request exceeds batch input file size")
            with self.db:
                self.db.execute("INSERT INTO requests(id,item,stage,line) VALUES (?,?,?,?)",
                                (key, item, stage, line))
        self.pending.add(key)
        return None

    def retry_errors(self):
        with self.db:
            self.db.execute("UPDATE requests SET job=NULL,error=NULL,answer=NULL WHERE error IS NOT NULL")

    def reject(self, item, stage, reason):
        # A completed provider response can still be unusable by a stage-specific parser.
        with self.db:
            self.db.execute("UPDATE requests SET error=? WHERE item=? AND stage=? AND answer IS NOT NULL",
                            (reason, item, stage))

    def flush(self):
        """Submit only this pass's ready work, split by encoded JSONL bytes and count."""
        ids, size = [], 0
        for key in sorted(self.pending):
            length, = self.db.execute("SELECT length(CAST(line AS BLOB))+1 FROM requests WHERE id=?", (key,)).fetchone()
            if ids and (size + length > MAX_BYTES or len(ids) >= self.batch_size):
                self._new_job(ids)
                ids, size = [], 0
            ids.append(key)
            size += length
        if ids:
            self._new_job(ids)
        self.pending.clear()

    def _new_job(self, ids):
        job = uuid4().hex
        with self.db:
            self.db.execute("INSERT INTO jobs(id,status) VALUES (?, 'prepared')", (job,))
            self.db.executemany("UPDATE requests SET job=? WHERE id=?", [(job, key) for key in ids])
        self._finish(job)

    def resume(self):
        for (job,) in self.db.execute("SELECT id FROM jobs WHERE status!='imported' ORDER BY rowid").fetchall():
            self._finish(job)

    def _finish(self, job):
        file_id, remote_id, state = self.db.execute(
            "SELECT input_file,remote_id,status FROM jobs WHERE id=?", (job,)).fetchone()
        if not file_id:
            with BytesIO() as data:
                for (line,) in self.db.execute("SELECT line FROM requests WHERE job=? ORDER BY id", (job,)):
                    data.write(line.encode() + b"\n")
                data.seek(0)
                file_id = self.client.files.create(file=(job + ".jsonl", data), purpose="batch").id
            with self.db:
                self.db.execute("UPDATE jobs SET input_file=? WHERE id=?", (file_id, job))
        if not remote_id:
            if state == "submitting":
                # Crash/timeout between provider acceptance and local commit.
                remote_id = next((b.id for b in self.client.batches.list(limit=100)
                                  if b.input_file_id == file_id and (b.metadata or {}).get("run_job") == job), None)
            if not remote_id:
                with self.db:
                    self.db.execute("UPDATE jobs SET status='submitting' WHERE id=?", (job,))
                remote_id = self.client.batches.create(
                    input_file_id=file_id, endpoint=ENDPOINT, completion_window="24h",
                    metadata={"run_job": job}, extra_headers={"Idempotency-Key": job}).id
            with self.db:
                self.db.execute("UPDATE jobs SET remote_id=?,status='submitted' WHERE id=?", (remote_id, job))
        print(f"Waiting for OpenAI batch {remote_id}", flush=True)
        while True:
            batch = self.client.batches.retrieve(remote_id)
            if batch.status in TERMINAL:
                break
            time.sleep(60)
        self._import(job, batch)

    def _import(self, job, batch):
        expected = {r[0] for r in self.db.execute("SELECT id FROM requests WHERE job=?", (job,))}
        seen = set()
        detail = batch.errors.model_dump_json() if batch.errors else batch.status
        with self.db:
            for file_id in (batch.output_file_id, batch.error_file_id):
                if not file_id:
                    continue
                for line in self.client.files.content(file_id).text.split("\n"):
                    if not line.strip():
                        continue
                    record = json.loads(line)
                    key = record.get("custom_id")
                    if key not in expected or key in seen:
                        raise ValueError(f"{batch.id}: unknown or duplicate custom_id {key}")
                    seen.add(key)
                    self.db.execute("INSERT INTO results VALUES (?,?,?)", (job, key, line))
                    try:
                        answer, error = response_text(record), None
                    except ValueError as exc:
                        answer, error = None, str(exc)
                    self.db.execute("UPDATE requests SET answer=?,error=? WHERE id=?", (answer, error, key))
            self.db.executemany("UPDATE requests SET error=? WHERE id=?",
                                [(f"{batch.status}: missing result ({detail})", key) for key in expected - seen])
            self.db.execute("UPDATE jobs SET status='imported',detail=? WHERE id=?", (detail, job))
