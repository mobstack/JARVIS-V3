"""Claude, through the Messages API (version 2026-10-21)."""
from __future__ import annotations

import base64
import json

from ..net import HttpError, Link, events
from . import Call, Done, Status, Text

VERSION = "2026-10-21"
_REASON = {"end_turn": "end", "stop_sequence": "end", "tool_use": "tools", "max_tokens": "length", "model_context_window_exceeded": "length",
           "pause_turn": "continue", "refusal": "refused"}


class Anthropic:
    name = "anthropic"
    vision = True

    def __init__(self, base_url, model, key, effort, web_search):
        self.link, self.model, self.key, self.effort, self.web_search = Link(base_url), model, key, effort, web_search
        self._dropped: set[str] = set()                         # optional features this model or account turned out not to have

    def _headers(self):
        return {"x-api-key": self.key, "anthropic-version": VERSION, "content-type": "application/json", "accept": "text/event-stream"}

    def check(self) -> str:
        """Cheapest possible proof that key and model work. Raises HttpError otherwise."""
        r = self.link.open("POST", "/v1/messages", self._headers(), {"model": self.model, "max_tokens": 16, "messages": [{"role": "user", "content": "Reply with OK."}]}, 30)
        r.read()
        self.link.finish(r)
        return self.model

    def body(self, system: str, messages: list, tools: list, max_tokens: int) -> dict:
        b = {"model": self.model, "max_tokens": max_tokens, "stream": True,
             "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
             "messages": [m for m in (self._message(m) for m in messages) if m["content"]]}
        if self.effort and "effort" not in self._dropped:
            b["output_config"] = {"effort": self.effort}
        t = [{"name": x["name"], "description": x["description"], "input_schema": x["schema"]} for x in tools]
        if tools and self.web_search and "web_search" not in self._dropped:
            t.append({"type": "web_search_20250305", "name": "web_search", "max_uses": 3})
        if t:
            b["tools"] = t
        return b

    def _part(self, p: dict) -> dict:
        if p["t"] == "image":
            return {"type": "image", "source": {"type": "base64", "media_type": p["media"], "data": base64.b64encode(p["data"]).decode()}}
        return {"type": "text", "text": p["text"]}

    def _message(self, m: dict) -> dict:
        if m["role"] == "user":
            return {"role": "user", "content": [self._part(p) for p in m["parts"] if p["t"] == "image" or p["text"].strip()]}
        if m["role"] == "tool":
            return {"role": "user", "content": [{"type": "tool_result", "tool_use_id": r["id"], "content": [self._part(p) for p in r["parts"] if p["t"] == "image" or p["text"].strip()],
                                                 **({"is_error": True} if r.get("error") else {})} for r in m["results"]]}
        raw = m.get("raw") or {}
        if raw.get("model") == self.model and raw.get("kind") == self.name:
            return {"role": "assistant", "content": raw["content"]}          # verbatim: thinking blocks must be returned unchanged
        out = [{"type": "text", "text": m["text"]}] if (m.get("text") or "").strip() else []
        out += [{"type": "tool_use", "id": c["id"], "name": c["name"], "input": c["args"]} for c in m.get("calls", ())]
        return {"role": "assistant", "content": out}

    def stream(self, system, messages, tools, max_tokens=4096):
        while True:
            try:
                r = self.link.open("POST", "/v1/messages", self._headers(), self.body(system, messages, tools, max_tokens), self.link.patience)
                break
            except HttpError as e:
                if e.status == 400 and not self._adapt(e.message):
                    raise
                if e.status != 400:
                    raise
        blocks: dict[int, dict] = {}
        partial: dict[int, list] = {}
        calls, reason, usage = [], "end_turn", {}
        for _, ev in events(r):
            t = ev.get("type")
            if t == "message_start":
                usage.update(ev["message"].get("usage") or {})
            elif t == "content_block_start":
                b = blocks[ev["index"]] = dict(ev["content_block"])
                if b["type"] in ("tool_use", "server_tool_use"):
                    partial[ev["index"]] = []
                    if b["type"] == "server_tool_use":
                        yield Status("Searching the web")
            elif t == "content_block_delta":
                i, d = ev["index"], ev["delta"]
                b, k = blocks[i], d.get("type")
                if k == "text_delta":
                    b["text"] = b.get("text", "") + d["text"]
                    yield Text(d["text"])
                elif k == "input_json_delta":
                    partial[i].append(d["partial_json"])
                elif k == "thinking_delta":
                    b["thinking"] = b.get("thinking", "") + d["thinking"]
                elif k == "signature_delta":
                    b["signature"] = b.get("signature", "") + d["signature"]
                elif k == "citations_delta":
                    b.setdefault("citations", [])
                    b["citations"] = (b["citations"] or []) + [d["citation"]]
            elif t == "content_block_stop":
                i = ev["index"]
                if i in partial:
                    text, bad = "".join(partial[i]), ""
                    try:
                        blocks[i]["input"] = json.loads(text) if text.strip() else {}
                    except ValueError:
                        blocks[i]["input"], bad = {}, "the tool arguments were cut off"
                    if blocks[i]["type"] == "tool_use":
                        calls.append(Call(blocks[i]["id"], blocks[i]["name"], blocks[i]["input"], bad))
            elif t == "message_delta":
                reason = ev["delta"].get("stop_reason") or reason
                usage.update({k: v for k, v in (ev.get("usage") or {}).items() if v is not None})
            elif t == "error":
                e = ev.get("error", {})
                self.link.abort()
                raise HttpError(529 if e.get("type") == "overloaded_error" else 500, e.get("message", "the stream failed"), e.get("type", ""))
            elif t == "message_stop":
                break
        r.read()
        self.link.finish(r)
        yield from calls
        content = [b for _, b in sorted(blocks.items()) if not (b["type"] == "text" and not b.get("text"))]
        yield Done(_REASON.get(reason, "end"), {
            "role": "assistant", "text": "".join(b["text"] for b in content if b["type"] == "text"),
            "calls": [{"id": c.id, "name": c.name, "args": c.args} for c in calls],
            "raw": {"kind": self.name, "model": self.model, "content": content}}, usage)

    def _adapt(self, message: str) -> bool:
        """An optional feature was refused: leave it out from now on and try again."""
        m = message.lower()
        for feature, words in (("web_search", ("web_search", "web search")), ("effort", ("output_config", "effort"))):
            if feature not in self._dropped and any(w in m for w in words):
                self._dropped.add(feature)
                return True
        return False
