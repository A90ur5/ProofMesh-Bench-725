"""Unit tests for contracts/pm-bridge/client.py using a local mock HTTP server."""

from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "contracts" / "pm-bridge"))
import client as pm_bridge  # noqa: E402


class _MockPMState:
    def __init__(self) -> None:
        self.deliveries: dict[tuple[str, str, str], dict] = {}
        self.reviewed: list[dict] = []
        self.drop_next_delivery_response = False


def _make_handler(state: _MockPMState):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args) -> None:  # noqa: A002
            return

        def _send_json(self, code: int, payload: dict) -> None:
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            if parsed.path == "/api/v4/projects":
                self._send_json(200, {"items": [{"project_id": "alpha", "visibility": "private"}], "next_after": None})
            elif parsed.path == "/api/v4/projects/alpha/work":
                self._send_json(200, {"items": [{"work_id": "w1", "status": "OPEN", "work_version": 1, "lease_epoch": 0}], "next_after": None})
            else:
                self._send_json(404, {"error": "project_resource_not_found"})

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            path = urlparse(self.path).path

            if path == "/api/v4/projects/alpha/work/w1/claim":
                self._send_json(200, {
                    "project_id": "alpha",
                    "work_id": "w1",
                    "work_version": body["work_version"],
                    "lease_epoch": body["expected_epoch"] + 1,
                    "holder_id": "author-1",
                })
                return

            if path == "/api/v4/projects/alpha/work/w1/deliveries":
                key = ("alpha", "w1", body["request_id"])
                if key in state.deliveries:
                    prev_body, prev_receipt = state.deliveries[key]
                    if prev_body != body:
                        self._send_json(409, {"error": "request_id_conflict"})
                        return
                    self._send_json(200, prev_receipt)
                    return
                content_sha = hashlib.sha256(body["content"].encode("utf-8")).hexdigest()
                receipt = {
                    "project_id": "alpha",
                    "work_id": "w1",
                    "delivery_id": "del-1",
                    "version": body["work_version"],
                    "request_id": body["request_id"],
                    "content_sha256": content_sha,
                }
                state.deliveries[key] = (body, receipt)
                if state.drop_next_delivery_response:
                    state.drop_next_delivery_response = False
                    self.connection.close()
                    return
                self._send_json(200, receipt)
                return

            if path == "/api/v4/projects/alpha/deliveries/del-1/review":
                state.reviewed.append(body)
                self._send_json(200, {
                    "delivery_id": "del-1",
                    "version": body["version"],
                    "review_status": body["decision"],
                    "reviewer_id": "plan-2",
                })
                return

            self._send_json(404, {"error": "project_route_not_found"})

    return Handler


class PMBridgeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.state = _MockPMState()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(self.state))
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base_url = f"http://127.0.0.1:{self.port}"

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def test_dry_run_makes_no_network_call(self) -> None:
        c = pm_bridge.PMBridgeClient(base_url="http://127.0.0.1:1", dry_run=True)
        res = c.list_work("alpha", claimable=True)
        self.assertTrue(res["dry_run"])
        self.assertEqual(res["method"], "GET")
        self.assertIn("claimable=true", res["url"])

    def test_full_claim_outbox_replay_and_review_flow(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            c = pm_bridge.PMBridgeClient(base_url=self.base_url, token="tok-1", outbox_dir=Path(td))
            works = c.list_work("alpha", claimable=True)
            self.assertEqual(works["items"][0]["work_id"], "w1")
            lease = c.claim_work("alpha", "w1", work_version=1, expected_epoch=0)
            self.assertEqual(lease["lease_epoch"], 1)

            cfg_sha = "a" * 64
            rec = c.prepare_delivery(
                project_id="alpha",
                work_id="w1",
                work_version=1,
                lease_epoch=1,
                request_id="req-100",
                kind="probe_report",
                config_sha256=cfg_sha,
                evidence_level="numerical",
                content_text='{"ok":true}',
            )
            # Simulate dropped response on first send; replay must reuse same request_id.
            self.state.drop_next_delivery_response = True
            with self.assertRaises(pm_bridge.BridgeError):
                c.submit_delivery(rec)

            receipt = c.submit_delivery(rec)
            self.assertEqual(receipt["delivery_id"], "del-1")
            self.assertEqual(receipt["content_sha256"], rec["expected_content_sha256"])

            # Mutating payload under the same request_id fails closed locally.
            with self.assertRaises(pm_bridge.BridgeError) as ctx:
                c.prepare_delivery(
                    project_id="alpha",
                    work_id="w1",
                    work_version=1,
                    lease_epoch=1,
                    request_id="req-100",
                    kind="probe_report",
                    config_sha256=cfg_sha,
                    evidence_level="numerical",
                    content_text='{"ok":false}',
                )
            self.assertEqual(ctx.exception.error_code, "request_id_conflict")

            # Self-review rejected before hitting server.
            with self.assertRaises(pm_bridge.BridgeError) as ctx2:
                c.review_delivery(
                    project_id="alpha",
                    delivery_id="del-1",
                    version=1,
                    decision="accepted",
                    note="self",
                    reviewer_id="author-1",
                    author_id="author-1",
                )
            self.assertEqual(ctx2.exception.error_code, "self_review_forbidden")

            rev = c.review_delivery(
                project_id="alpha",
                delivery_id="del-1",
                version=1,
                decision="accepted",
                note="verified numerical record",
                reviewer_id="plan-2",
                author_id="author-1",
            )
            self.assertEqual(rev["review_status"], "accepted")

    def test_rejects_oversized_delivery_content(self) -> None:
        c = pm_bridge.PMBridgeClient(base_url=self.base_url, dry_run=True)
        with self.assertRaises(pm_bridge.BridgeError):
            c.prepare_delivery(
                project_id="alpha",
                work_id="w1",
                work_version=1,
                lease_epoch=1,
                request_id="req-big",
                kind="probe_report",
                config_sha256="b" * 64,
                evidence_level="numerical",
                content_text="x" * (pm_bridge.MAX_DELIVERY_CONTENT_BYTES + 1),
            )


if __name__ == "__main__":
    unittest.main()
