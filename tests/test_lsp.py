import json
import subprocess
import sys
import unittest
from pathlib import Path

from tavik.lsp import TavikLanguageServer

ROOT = Path(__file__).resolve().parents[1]
URI = "file:///tmp/lsp_sample.tvk"

VALID_SOURCE = """import std::string

fn helper(value: i32) -> i32 !{} {
    return value + 1
}

fn main() -> i32 !{} {
    let text: String = string::concat("ta", "vik")
    let n: i32 = string::len(text)
    return helper(n)
}
"""


def encode(message: dict) -> bytes:
    payload = json.dumps(message).encode("utf-8")
    return f"Content-Length: {len(payload)}\r\n\r\n".encode("ascii") + payload


def decode_frames(data: bytes) -> list[dict]:
    messages = []
    index = 0
    while index < len(data):
        header_end = data.find(b"\r\n\r\n", index)
        if header_end < 0:
            break
        header = data[index:header_end].decode("ascii")
        length = None
        for line in header.split("\r\n"):
            if line.lower().startswith("content-length:"):
                length = int(line.split(":", 1)[1].strip())
        if length is None:
            break
        body_start = header_end + 4
        body = data[body_start:body_start + length]
        messages.append(json.loads(body.decode("utf-8")))
        index = body_start + length
    return messages


class LspProtocolTests(unittest.TestCase):
    def test_stdio_server_lifecycle_diagnostics_hover_completion_and_definition(self):
        lines = VALID_SOURCE.splitlines()
        hover_char = lines[7].index("string::concat") + 2
        definition_char = lines[9].index("helper") + 1
        messages = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"rootUri": None}},
            {"jsonrpc": "2.0", "method": "initialized", "params": {}},
            {"jsonrpc": "2.0", "method": "textDocument/didOpen", "params": {
                "textDocument": {"uri": URI, "languageId": "tavik", "version": 1, "text": VALID_SOURCE},
            }},
            {"jsonrpc": "2.0", "id": 2, "method": "textDocument/hover", "params": {
                "textDocument": {"uri": URI}, "position": {"line": 7, "character": hover_char},
            }},
            {"jsonrpc": "2.0", "id": 3, "method": "textDocument/completion", "params": {
                "textDocument": {"uri": URI}, "position": {"line": 7, "character": hover_char},
            }},
            {"jsonrpc": "2.0", "id": 4, "method": "textDocument/documentSymbol", "params": {
                "textDocument": {"uri": URI},
            }},
            {"jsonrpc": "2.0", "id": 5, "method": "textDocument/definition", "params": {
                "textDocument": {"uri": URI}, "position": {"line": 9, "character": definition_char},
            }},
            {"jsonrpc": "2.0", "method": "textDocument/didChange", "params": {
                "textDocument": {"uri": URI, "version": 2},
                "contentChanges": [{"text": "fn main() -> Unit !{} {\n    let x: i32 = true\n}\n"}],
            }},
            {"jsonrpc": "2.0", "method": "textDocument/didChange", "params": {
                "textDocument": {"uri": URI, "version": 3},
                "contentChanges": [{"text": VALID_SOURCE}],
            }},
            {"jsonrpc": "2.0", "id": 9, "method": "workspace/unknownMethod", "params": {}},
            {"jsonrpc": "2.0", "id": 6, "method": "shutdown", "params": {}},
            {"jsonrpc": "2.0", "method": "exit", "params": {}},
        ]
        proc = subprocess.run(
            [sys.executable, "-m", "tavik", "lsp"],
            cwd=ROOT,
            input=b"".join(encode(message) for message in messages),
            capture_output=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", "replace"))
        frames = decode_frames(proc.stdout)
        responses = {item["id"]: item for item in frames if "id" in item}
        notifications = [item for item in frames if item.get("method") == "textDocument/publishDiagnostics"]

        initialize = responses[1]["result"]
        self.assertEqual(initialize["serverInfo"]["name"], "tavik-lsp")
        capabilities = initialize["capabilities"]
        self.assertTrue(capabilities["hoverProvider"])
        self.assertTrue(capabilities["completionProvider"])
        self.assertEqual(capabilities["textDocumentSync"]["change"], 1)

        self.assertEqual(notifications[0]["params"]["diagnostics"], [])
        hover = responses[2]["result"]["contents"]["value"]
        self.assertIn("string::concat", hover)
        labels = {item["label"] for item in responses[3]["result"]}
        self.assertIn("string::concat", labels)
        self.assertIn("math::sqrt", labels)
        self.assertIn("helper", labels)
        self.assertIn("fn", labels)
        symbols = {item["name"] for item in responses[4]["result"]}
        self.assertEqual(symbols, {"helper", "main"})
        definition = responses[5]["result"]
        self.assertEqual(definition["uri"], URI)
        self.assertEqual(definition["range"]["start"]["line"], 2)
        self.assertEqual(responses[9]["error"]["code"], -32601)
        self.assertIsNone(responses[6]["result"])
        self.assertIn("TYPE_MISMATCH_001", [d["code"] for d in notifications[1]["params"]["diagnostics"]])
        self.assertEqual(notifications[2]["params"]["diagnostics"], [])

    def test_parser_errors_are_reported_as_diagnostics(self):
        server = TavikLanguageServer()
        sent: list[dict] = []
        server.send = sent.append  # type: ignore[method-assign]
        uri = "file:///tmp/broken.tvk"
        server.handle({
            "jsonrpc": "2.0", "method": "textDocument/didOpen",
            "params": {"textDocument": {"uri": uri, "text": "fn main() -> Unit !{} {\n"}},
        })
        diagnostic = sent[0]["params"]["diagnostics"][0]
        self.assertEqual(diagnostic["source"], "tavik")
        self.assertEqual(diagnostic["severity"], 1)
        self.assertTrue(diagnostic["message"])

    def test_exit_without_shutdown_sets_nonzero_exit_code(self):
        server = TavikLanguageServer()
        self.assertFalse(server.handle({"jsonrpc": "2.0", "method": "exit", "params": {}}))
        self.assertEqual(server.exit_code, 1)


if __name__ == "__main__":
    unittest.main()
