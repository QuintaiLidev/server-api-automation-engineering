"""Synthetic controls for credential-safe APIClient logs; no external access."""

import logging
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import requests

from autofw.utils.api_client import APIClient, logger
from autofw.utils.response_builder import build_response


@pytest.mark.mock
def test_actual_loopback_transport_passes_request_unchanged_without_logging_values(caplog):
    values = {
        "path": "fixture_path_4829",
        "query": "fixture_query_4829",
        "body": "fixture_password_4829",
        "cookie": "fixture_cookie_4829",
        "header": "fixture_custom_4829",
        "auth": "fixture_auth_4829",
    }
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            seen.append((self.path, self.headers, self.rfile.read(
                int(self.headers.get("Content-Length", 0)))))
            self.send_response(201)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        c = APIClient(f"http://127.0.0.1:{server.server_port}", retries=0)
        with caplog.at_level(logging.INFO, logger=logger.name):
            resp = c.post(
                f"/login/{values['path']}?token={values['query']}",
                json={"password": values["body"]},
                headers={"Cookie": values["cookie"], "X-Custom-Key": values["header"]},
                auth=("fixture", values["auth"]),
            )
        assert resp.status_code == 201 and len(seen) == 1
        assert values["path"] in seen[0][0] and values["query"] in seen[0][0]
        assert values["body"].encode() in seen[0][2]
        assert seen[0][1]["Cookie"] == values["cookie"]
        assert seen[0][1]["X-Custom-Key"] == values["header"]
        assert requests.auth._basic_auth_str("fixture", values["auth"]) == (
            seen[0][1]["Authorization"]
        )
        for secret in values.values():
            assert secret not in caplog.text
        assert "***REDACTED***" in caplog.text
        req_id = re.search(r"\[REQ ([0-9a-f]{8})\]", caplog.text).group(1)
        assert f"[RESP {req_id}]" in caplog.text
        assert "status=201" in caplog.text and "elapsed_ms=" in caplog.text
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


@pytest.mark.mock
def test_retry_status_and_exception_never_expose_payload_or_exception_text(monkeypatch, caplog):
    c = APIClient("http://127.0.0.1:1", retries=1, backoff=0)
    calls = []

    def fake_request(method, url, **kwargs):
        calls.append((url, kwargs))
        if len(calls) == 1:
            return build_response(503, {"message": "fixture_response_581"}, url=url)
        raise requests.exceptions.ReadTimeout("fixture_exception_secret_581")

    monkeypatch.setattr(c.session, "request", fake_request)
    with caplog.at_level(logging.INFO, logger=logger.name):
        with pytest.raises(requests.exceptions.ReadTimeout):
            c.get("/private/fixture_path_581?key=fixture_query_581",
                  params={"token": "fixture_param_581"}, cookies={"session": "fixture_cookie_581"})

    assert len(calls) == 2
    for marker in ("fixture_exception_secret_581", "fixture_response_581", "fixture_path_581",
                   "fixture_query_581", "fixture_param_581", "fixture_cookie_581"):
        assert marker not in caplog.text
    assert "status=503" in caplog.text
    assert "ReadTimeout" in caplog.text and "retries_exhausted after 2 attempts" in caplog.text
    ids = re.findall(r"\[(?:REQ|RESP|RETRY|ERR|FAIL) ([0-9a-f]{8})\]", caplog.text)
    assert len(ids) == 5 and len(set(ids)) == 1
    assert all(record.exc_info is None for record in caplog.records)


@pytest.mark.mock
def test_form_and_file_arguments_do_not_go_to_framework_log(monkeypatch, caplog):
    c = APIClient("http://127.0.0.1:1", retries=0)
    captured = {}

    def fake_request(method, url, **kwargs):
        captured.update(kwargs)
        return build_response(200, {"ok": True}, url=url)

    monkeypatch.setattr(c.session, "request", fake_request)
    with caplog.at_level(logging.INFO, logger=logger.name):
        c.post("/form", data={"password": "fixture_form_900"},
               files={"upload": ("fixture_file_900.txt", b"fixture_bytes_900")})
    assert captured["files"]["upload"][1] == b"fixture_bytes_900"
    assert captured["data"]["password"] == "fixture_form_900"
    assert all(marker not in caplog.text for marker in (
        "fixture_form_900", "fixture_file_900", "fixture_bytes_900"
    ))
