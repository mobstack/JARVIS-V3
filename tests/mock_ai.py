"""A stand-in for the AI services that enforces their documented rules, so the adapters can be tested without a key.

Anthropic rules checked: version header, no sampling parameters, alternating roles, non-empty text blocks, every tool_use
answered first thing in the next message, thinking blocks returned untouched. OpenAI rules: tool messages follow their calls,
reasoning_effort "none" when tools are sent, max_completion_tokens instead of max_tokens.
"""
import base64
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SIGNATURE = "sig-0123456789"


class MockAI(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, script=None):
        super().__init__(("127.0.0.1", 0), Handler)
        self.requests, self.script, self.fail, self.delay = [], script or (lambda text, req: "Good evening, sir."), [], 0.0
        threading.Thread(target=self.serve_forever, daemon=True).start()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server_address[1]}"


class Bad(Exception):
    pass


def check_anthropic(h, b):
    def need(ok, why):
        if not ok:
            raise Bad(why)
    need(h.get("anthropic-version") == "2026-10-21", "anthropic-version header")
    need(h.get("x-api-key") == "test-key", "KEY")
    need(not {"temperature", "top_p", "top_k"} & set(b), "sampling parameters are not accepted")
    need(b.get("max_tokens", 0) > 0 and b.get("model"), "max_tokens and model are required")
    msgs = b["messages"]
    need(msgs and msgs[0]["role"] == "user", "first message must be from the user")
    for i, m in enumerate(msgs):
        need(isinstance(m["content"], str) or m["content"], f"messages.{i}: content must not be empty")
        blocks = m["content"] if isinstance(m["content"], list) else [{"type": "text", "text": m["content"]}]
        for x in blocks:
            if x["type"] == "text":
                need(x["text"].strip(), "text content blocks must contain non-whitespace text")
            if x["type"] == "image":
                need(base64.b64decode(x["source"]["data"])[:2] == b"\xff\xd8" and x["source"]["media_type"] == "image/jpeg", "image data does not match its media type")
            if x["type"] == "thinking":
                need(x.get("signature") == SIGNATURE, "thinking block was modified")
        used = [x["id"] for x in blocks if x["type"] == "tool_use"]
        if used:
            need(m["role"] == "assistant" and i + 1 < len(msgs), "tool_use without tool_result")
            got = [x.get("tool_use_id") for x in msgs[i + 1]["content"][:len(used)]]
            need(got == used, f"tool_result blocks must come first and match: {got} vs {used}")
    need(msgs[-1]["role"] == "user", "last message must be from the user")


def check_openai(h, b):
    def need(ok, why):
        if not ok:
            raise Bad(why)
    need(h.get("authorization") == "Bearer test-key", "KEY")
    need("max_tokens" not in b, "Unsupported parameter: 'max_tokens'. Use 'max_completion_tokens' instead.")
    need(not b.get("tools") or b.get("reasoning_effort") == "none", "function calling requires reasoning_effort none")
    waiting = []
    for m in b["messages"]:
        if m["role"] == "tool":
            need(m["tool_call_id"] in waiting and isinstance(m["content"], str), "tool message without a matching call")
            waiting.remove(m["tool_call_id"])
        else:
            need(not waiting, f"missing tool replies: {waiting}")
        for t in m.get("tool_calls", []):
            need(t["extra_content"]["google"]["thought_signature"] == SIGNATURE, "thought signature was lost")
            json.loads(t["function"]["arguments"])
            waiting.append(t["id"])


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def reply(self, status, obj, extra=()):
        raw = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(raw)))
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self):
        s = self.server
        b = json.loads(self.rfile.read(int(self.headers["content-length"])))
        s.requests.append((self.path, dict(self.headers), b))
        if s.fail:
            status, kind, msg = s.fail.pop(0)
            return self.reply(status, {"type": "error", "error": {"type": kind, "message": msg}}, [("retry-after", "0")] if status == 429 else [])
        claude = self.path == "/v1/messages"
        try:
            (check_anthropic if claude else check_openai)({k.lower(): v for k, v in self.headers.items()}, b)
        except Bad as e:
            return self.reply(401 if str(e) == "KEY" else 400, {"type": "error", "error": {"type": "authentication_error" if str(e) == "KEY" else "invalid_request_error", "message": "invalid x-api-key" if str(e) == "KEY" else str(e)}})
        text = ""
        for m in b["messages"]:
            c = m["content"]
            if m["role"] == "user":
                t = c if isinstance(c, str) else " ".join(x.get("text", "") for x in c if x["type"] == "text")
                text = t or text
        answer = s.script(text, b)
        if not b.get("stream"):
            return self.reply(200, {"content": [{"type": "text", "text": "OK"}], "choices": [{"message": {"content": "OK"}}]})
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("transfer-encoding", "chunked")
        self.end_headers()
        try:
            (self.stream_claude if claude else self.stream_openai)(answer)
            self.wfile.write(b"0\r\n\r\n")
        except (BrokenPipeError, ConnectionResetError):
            s.aborted = True
            self.close_connection = True

    def ev(self, obj, name=None):
        raw = ((f"event: {name}\n" if name else "") + "data: " + (obj if isinstance(obj, str) else json.dumps(obj)) + "\n\n").encode()
        self.wfile.write(b"%x\r\n%s\r\n" % (len(raw), raw))
        self.wfile.flush()

    def stream_claude(self, answer):
        """answer: text, or a list mixing text and (tool name, args) tuples"""
        e = lambda o: self.ev(o, o["type"])                                       # noqa: E731
        e({"type": "message_start", "message": {"id": "msg_1", "role": "assistant", "content": [], "usage": {"input_tokens": 900, "output_tokens": 1}}})
        e({"type": "content_block_start", "index": 0, "content_block": {"type": "thinking", "thinking": "", "signature": ""}})
        e({"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": "Let me see."}})
        e({"type": "content_block_delta", "index": 0, "delta": {"type": "signature_delta", "signature": SIGNATURE}})
        e({"type": "content_block_stop", "index": 0})
        e({"type": "ping"})
        i, tools = 1, False
        for part in answer if isinstance(answer, list) else [answer]:
            if isinstance(part, str):
                e({"type": "content_block_start", "index": i, "content_block": {"type": "text", "text": ""}})
                for k in range(0, len(part), 7):
                    e({"type": "content_block_delta", "index": i, "delta": {"type": "text_delta", "text": part[k:k + 7]}})
                    time.sleep(self.server.delay)
            else:
                tools = True
                e({"type": "content_block_start", "index": i, "content_block": {"type": "tool_use", "id": f"toolu_{len(self.server.requests)}_{i}", "name": part[0], "input": {}}})
                raw = json.dumps(part[1])
                for k in range(0, len(raw), 9):
                    e({"type": "content_block_delta", "index": i, "delta": {"type": "input_json_delta", "partial_json": raw[k:k + 9]}})
            e({"type": "content_block_stop", "index": i})
            i += 1
        e({"type": "message_delta", "delta": {"stop_reason": "tool_use" if tools else "end_turn", "stop_sequence": None}, "usage": {"output_tokens": 40}})
        e({"type": "message_stop"})

    def stream_openai(self, answer):
        n, tools = 0, False
        for part in answer if isinstance(answer, list) else [answer]:
            if isinstance(part, str):
                for k in range(0, len(part), 7):
                    self.ev({"choices": [{"index": 0, "delta": {"content": part[k:k + 7]}, "finish_reason": None}]})
                    time.sleep(self.server.delay)
            else:
                tools, raw = True, json.dumps(part[1])
                self.ev({"choices": [{"index": 0, "delta": {"tool_calls": [{"index": n, "id": f"call_{len(self.server.requests)}_{n}", "type": "function", "function": {"name": part[0], "arguments": ""},
                                                                          "extra_content": {"google": {"thought_signature": SIGNATURE}}}]}}]})
                for k in range(0, len(raw), 9):
                    self.ev({"choices": [{"index": 0, "delta": {"tool_calls": [{"index": n, "function": {"arguments": raw[k:k + 9]}}]}}]})
                n += 1
        self.ev({"choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls" if tools else "stop"}]})
        self.ev({"choices": [], "usage": {"prompt_tokens": 900, "completion_tokens": 40}})
        self.ev("[DONE]")
