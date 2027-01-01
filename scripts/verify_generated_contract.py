"""Generate real contract tests and execute through framework against loopback only."""
import json
import os
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    generator = Path(sys.argv[1]).resolve()
    output = Path(sys.argv[2]).resolve()
    output.mkdir(parents=True, exist_ok=True)
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            seen.append({"method": "POST", "path": self.path,
                         "body": json.loads(self.rfile.read(int(self.headers["Content-Length"])))})
            self.send_response(201)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"id":73,"created":true}')

        def log_message(self, *_args):
            pass

    cases = [
        ("correct", {"status_code": 201, "content_type": "application/json",
                     "json": {"id": 73, "created": True}}, "1", 0, 1),
        ("wrong_status", {"status_code": 200}, "1", 1, 1),
        ("wrong_json", {"status_code": 201, "json": {"id": 73, "created": 1}}, "1", 1, 1),
        ("wrong_media", {"status_code": 201, "content_type": "text/plain"}, "1", 1, 1),
        ("disabled", {"status_code": 201}, "0", 0, 0),
        ("missing_expected", {}, "1", 1, 0),
        ("unresolved_token", {"status_code": 201}, "1", 1, 0),
    ]
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    results = []
    try:
        with tempfile.TemporaryDirectory(prefix="generated-contract-", dir=ROOT / "tests") as tmp:
            temp = Path(tmp)
            for name, contract, enabled, expected_exit, expected_requests in cases:
                spec = {"name": name, "method": "POST",
                        "url": f"http://127.0.0.1:{server.server_port}/users?case={name}",
                        "json": {"name": "synthetic"},
                        "headers": {"Authorization": "Bearer synthetic-only"},
                        "expected": contract}
                if name == "unresolved_token":
                    spec["headers"]["Authorization"] = "Bearer ${token}"
                spec_path = temp / f"{name}.json"
                spec_path.write_text(json.dumps(spec), encoding="utf-8")
                before = len(seen)
                gen = subprocess.run(
                    [sys.executable, "-m", "api_test_gen.cli", "generate", "--input",
                     str(spec_path), "--output", str(temp)],
                    cwd=generator, env={**os.environ, "PYTHONPATH": str(generator / "src")},
                    capture_output=True, text=True, timeout=30, check=True)
                assert len(seen) == before, "generator sent a request"
                case = temp / name / "tests" / f"test_{name}.py"
                (output / f"test_{name}.py.txt").write_text(case.read_text())
                (output / f"{name}.generation.log").write_text(gen.stdout + gen.stderr)
                env = {**os.environ, "API_TEST_GEN_RUN": enabled,
                       "API_TEST_GEN_TRANSPORT": "framework"}
                result = subprocess.run(
                    [sys.executable, "-m", "pytest", str(case), "--junitxml",
                     str(output / f"{name}.xml"), "--html", str(output / f"{name}.html")],
                    cwd=ROOT, env=env, capture_output=True, text=True, timeout=30, check=False)
                (output / f"{name}.log").write_text(result.stdout + result.stderr)
                actual_requests = len(seen) - before
                assert result.returncode == expected_exit, (name, result.stdout, result.stderr)
                assert actual_requests == expected_requests, (name, actual_requests)
                results.append({"case": name, "expected_exit": expected_exit,
                                "actual_exit": result.returncode, "requests": actual_requests,
                                "expected_requests": expected_requests})
                if actual_requests:
                    assert seen[-1]["method"] == "POST"
                    assert seen[-1]["body"] == {"name": "synthetic"}
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    (output / "http-observations.json").write_text(json.dumps(seen, indent=2))
    (output / "control-results.json").write_text(json.dumps(results, indent=2))
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
