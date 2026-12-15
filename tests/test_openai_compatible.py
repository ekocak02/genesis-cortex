import json
import os
import ssl
import unittest
from unittest.mock import patch

from genesis_cortex import openai_compatible

from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from time import sleep


@contextmanager
def endpoint(reply):
    # A disposable synthetic server. Its responses and credentials are test literals.
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            requests.append((self.path, dict(self.headers), body))
            status, headers, response = reply(len(requests))
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            self.end_headers()
            try:
                self.wfile.write(response)
            except OSError:
                pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/v1", requests
        finally:
            server.shutdown()
            worker.join()


def json_reply(value):
    raw = json.dumps(value).encode()
    return 200, {"Content-Type": "application/json", "Content-Length": str(len(raw))}, raw


def config(url, **options):
    return {"provider": "openai-compatible", "model": "fixture-embedding",
            "options": {"base_url": url, **options}}


class OpenAICompatibleTests(unittest.TestCase):
    def test_float_batch_and_index_order_without_implicit_auth(self):
        reply = {"data": [{"index": 1, "embedding": [0, 1]}, {"index": 0, "embedding": [1, 0]}]}
        with endpoint(lambda _: json_reply(reply)) as (url, requests), patch.dict(
                os.environ, {"OPENAI_API_KEY": "dummy-unused-openai-key", "HTTP_PROXY": "http://127.0.0.1:1", "NO_PROXY": ""}):
            adapter = openai_compatible.create(config(url + "/", dimensions=2))
            self.assertEqual(requests, [])
            self.assertEqual(adapter.encode(["one", "two"], "passage: "), [[1.0, 0.0], [0.0, 1.0]])
        path, headers, body = requests[0]
        self.assertEqual(path, "/v1/embeddings")
        self.assertNotIn("Authorization", headers)
        self.assertEqual(json.loads(body), {"model": "fixture-embedding", "input": ["passage: one", "passage: two"],
                                           "encoding_format": "float", "dimensions": 2})

    def test_key_is_explicit_and_redirect_never_replays_request(self):
        with endpoint(lambda _: (307, {"Location": "/sink"}, b"private provider error")) as (url, requests), patch.dict(
                os.environ, {"CORTEX_FIXTURE_KEY": "dummy-cortex-key"}):
            adapter = openai_compatible.create(config(url, api_key_env="CORTEX_FIXTURE_KEY"))
            with self.assertRaises(ValueError) as caught:
                adapter.encode(["synthetic passage secret"], "")
        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0][1]["Authorization"], "Bearer dummy-cortex-key")
        for value in ("private provider error", "synthetic passage secret", "dummy-cortex-key", url):
            self.assertNotIn(value, str(caught.exception))

    def test_prefix_overrides_can_be_empty_without_changing_unset_default(self):
        reply = {"data": [{"index": 0, "embedding": [1]}]}
        with endpoint(lambda _: json_reply(reply)) as (url, requests):
            adapter = openai_compatible.create(config(url, query_prefix="", passage_prefix="document: "))
            adapter.encode(["question"], "query: ")
            adapter.encode(["paragraph"], "passage: ")
            openai_compatible.create(config(url)).encode(["question"], "query: ")
        self.assertEqual([json.loads(body)["input"] for _, _, body in requests],
                         [["question"], ["document: paragraph"], ["query: question"]])

    def test_rejects_forged_or_nonfinite_vectors(self):
        good = {"index": 0, "embedding": [1.0, 2.0]}
        for row in (good, {"index": True, "embedding": [1.0, 2.0]}, {"index": 3, "embedding": [1.0, 2.0]},
                    {"index": 1, "embedding": [1.0]}, {"index": 1, "embedding": [float("nan"), 1.0]},
                    {"index": 1, "embedding": [True, 1.0]}, {"index": 1, "embedding": "opaque"}):
            with self.subTest(row=row), endpoint(lambda _: json_reply({"data": [good, row]})) as (url, _):
                with self.assertRaises(ValueError):
                    openai_compatible.create(config(url)).encode(["one", "two"], "query: ")
        with endpoint(lambda _: json_reply({"data": [good]})) as (url, _):
            with self.assertRaises(ValueError):
                openai_compatible.create(config(url, dimensions=3)).encode(["one"], "")

    def test_validates_https_prefix_and_loopback_http(self):
        for url in ("http://example.org/v1", "http://127.0.0.1.example.org/v1", "https://fixture" + "@" + "example.org/v1",
                    "https://example.org/v1?token=synthetic", "https://example.org/v1#draft", "https://example.org/v1/../other",
                    "http://[::1]ignored/v1", "https://example.org:/v1"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                openai_compatible.create(config(url))
        openai_compatible.create(config("https://example.org/compatible/v1"))
        openai_compatible.create(config("http://[::1]:8080/v1"))
        with endpoint(lambda _: json_reply({"data": [{"index": 0, "embedding": [1]}]})) as (url, requests):
            adapter = openai_compatible.create(config(url.replace("127.0.0.1", "localhost")))
            self.assertEqual(adapter.encode(["sample"], ""), [[1.0]])
            self.assertTrue(requests[0][1]["Host"].startswith("localhost:"))

    def test_https_preserves_certificate_validation_without_tls_key_logging(self):
        with patch.object(openai_compatible, "HTTPSConnection") as connection, patch.dict(
                os.environ, {"SSLKEYLOGFILE": os.devnull}):
            connection.return_value.connect.side_effect = OSError("synthetic private detail")
            adapter = openai_compatible.create(config("https://example.org/v1"))
            with self.assertRaises(ValueError) as caught:
                adapter.encode(["sample"], "")
        context = connection.call_args.kwargs["context"]
        self.assertTrue(context.check_hostname)
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertIsNone(context.keylog_filename)
        self.assertNotIn("synthetic private detail", str(caught.exception))

    def test_response_cap_and_socket_timeout(self):
        with endpoint(lambda _: (200, {}, b"x" * 100)) as (url, _), patch.object(
                openai_compatible, "_MAX_RESPONSE_BYTES", 64):
            with self.assertRaises(ValueError):
                openai_compatible.create(config(url)).encode(["sample"], "")

        def slow(_):
            sleep(0.25)
            return json_reply({"data": []})

        with endpoint(slow) as (url, requests):
            with self.assertRaises(ValueError):
                openai_compatible.create(config(url, timeout=0.05)).encode(["sample"], "")
            self.assertEqual(len(requests), 1)

    def test_missing_named_credential_and_invalid_inputs_send_nothing(self):
        with endpoint(lambda _: json_reply({})) as (url, requests), patch.dict(os.environ, {}, clear=True):
            protected = openai_compatible.create(config(url, api_key_env="CORTEX_FIXTURE_MISSING"))
            with self.assertRaises(ValueError):
                protected.encode(["sample"], "")
            adapter = openai_compatible.create(config(url))
            for texts in ([""], [None], ["sample", "\ud800"]):
                with self.assertRaises(ValueError):
                    adapter.encode(texts, "")
            self.assertEqual(adapter.encode([], ""), [])
            self.assertEqual(requests, [])


if __name__ == "__main__":
    unittest.main()
