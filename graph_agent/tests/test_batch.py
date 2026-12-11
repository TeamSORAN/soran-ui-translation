import csv
import io
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import run
from common import read, read_targets


class BatchTests(unittest.TestCase):
    def test_default_and_custom_csv_with_real_browser_and_fixed_responses(self):
        def fixed_ask(client, kind, data):
            answer = "열기" if kind == "Translate" else "The screen displays Open."
            client.calls.append({
                "attempted": True, "answer": answer, "stage": kind, "data": data,
                "usage": {"input_tokens": 3, "output_tokens": 2, "total_tokens": 5},
            })
            return answer

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            handler = partial(SimpleHTTPRequestHandler, directory=tmp)
            with ThreadingHTTPServer(("127.0.0.1", 0), handler) as http:
                worker = Thread(target=http.serve_forever, daemon=True)
                worker.start()
                self.addCleanup(worker.join, 2)
                base = f"http://127.0.0.1:{http.server_port}"
                for name in ("a.html", "b.html"):
                    (root / name).write_text("<h1>Open</h1>")
                path = root / "targets.csv"
                path.write_text(
                    "원문,sol,sol+선행연구,ui 문구에 대한 설명,검수 주소,사이트,접속 범위\n"
                    f"Open,SECRET,,,,Study,\n"
                    f"Open,SECRET,,PRIVATE,{base}/a.html,Study,\n"
                    f"Open,SECRET,,PRIVATE,{base}/b.html,Study,\n",
                    encoding="utf-8-sig",
                )
                batch = root / "batch"
                try:
                    with patch.object(run, "ROOT", root), patch.object(run.Sol, "ask", fixed_ask):
                        with redirect_stdout(io.StringIO()):
                            self.assertEqual(run.main(["--output", str(batch)]), 1)
                            bad = root / "custom.csv"
                            bad.write_text("사이트,원문,검수 주소\nStudy,Open,invalid\n")
                            self.assertEqual(run.main([str(bad), "--output", str(root / "custom")]), 1)
                finally:
                    http.shutdown()
            with (batch / "results.csv").open(encoding="utf-8-sig", newline="") as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual([r["상태"] for r in rows], ["incomplete", "complete", "complete"])
            self.assertIn("검수 주소", rows[0]["실패 사유"])
            for index, name in enumerate(("a.html", "b.html"), 1):
                folder = batch / rows[index]["결과 폴더"]
                target = read(folder / "history.json")["target"]
                self.assertEqual(target, {"site": "Study", "url": f"{base}/{name}", "source": "Open"})
                calls = (folder / "calls.json").read_text()
                self.assertNotIn("SECRET", calls)
                self.assertNotIn("PRIVATE", calls)
                self.assertTrue(read(folder / "graph.json")["pages"])
                self.assertEqual(read(folder / "translation.json")["korean"], rows[index]["한국어 번역"])
            summary = read(batch / "summary.json")
            self.assertEqual((summary["rows"], summary["complete"], summary["incomplete"]), (3, 2, 1))
            self.assertEqual(summary["llm_successes"], 4)
            self.assertEqual(summary["tokens"], {"input_tokens": 12, "output_tokens": 8, "total_tokens": 20})
            self.assertTrue(summary["usage_complete"])

    def test_required_header_and_empty_csv(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sample.csv"
            for content, message in [("사이트,원문\n", "검수 주소"), ("사이트,검수 주소,원문\n", "데이터 행")]:
                path.write_text(content)
                with self.subTest(content=content), self.assertRaisesRegex(ValueError, message):
                    read_targets(path)
