"""Any service that speaks the Chat Completions format: OpenAI, Gemini, OpenRouter, Ollama, LM Studio ..."""
from __future__ import annotations

import base64
import json

from ..net import HttpError, Link, events
from . import Call, Done, Text


class OpenAICompatible:
    name = "openai"
    vision = True

    def __init__(self, base_url, model, key, effort, quirks=()):
        self.link, self.model, self.key, self.effort, self.quirks = Link(base_url), model, key, effort, set(quirks)
        self._dropped: set[str] = set()

    def _headers(self):
        h = {"content-type": "application/json", "accept": "text/event-stream"}
        if self.key:
            h["authorization"] = "Bearer " + self.key
        return h

    def check(self) -> str:
        b = {"model": self.model, "messages": [{"role": "user", "content": "Reply with OK."}]}
        self._options(b, 300, False)
        while True:
            try:
                r = self.link.open("POST", "/chat/completions", self._headers(), b, 60)
                r.read()
                self.link.finish(r)
                return self.model
            except HttpError as e:
                if e.status != 400 or not self._adapt(e.message):
                    raise
                b = {k: v for k, v in b.items() if k in ("model", "messages")}
                self._options(b, 300, False)

    def _options(self, b: dict, max_tokens: int, tools: bool):
        if "limit" not in self._dropped:
            b["max_completion_tokens" if "completion_tokens" in self.quirks else "max_tokens"] = max_tokens
        if "effort" not in self._dropped:
            if "no_reasoning" in self.quirks:
                b["reasoning_effort"] = "none"                 # OpenAI: tools in Chat Completions need this
            elif "effort" in self.quirks and self.effort:
                b["reasoning_effort"] = self.effort

    def body(self, system, messages, tools, max_tokens) -> dict:
        out = [{"role": "system", "content": system}]
        for m in messages:
            out += self._message(m)
        b = {"model": self.model, "stream": True, "messages": out}
        self._options(b, max_tokens, bool(tools))
        if tools and "tools" not in self._dropped:
            b["tools"] = [{"type": "function", "function": {"name": t["name"], "description": t["description"], "parameters": t["schema"]}} for t in tools]
        return b

    def _part(self, p: dict) -> dict:
        if p["t"] == "image":
            return {"type": "image_url", "image_url": {"url": f"data:{p['media']};base64,{base64.b64encode(p['data']).decode()}"}}
        return {"type": "text", "text": p["text"] or " "}

    def _message(self, m: dict) -> list:
        if m["role"] == "user":
            parts = [self._part(p) for p in m["parts"]]
            return [{"role": "user", "content": parts[0]["text"] if len(parts) == 1 and parts[0]["type"] == "text" else parts}]
        if m["role"] == "tool":                                  # tool messages carry text only, so pictures follow as a user message
            out, pictures = [], []
            for r in m["results"]:
                out.append({"role": "tool", "tool_call_id": r["id"], "content": "\n".join(p["text"] for p in r["parts"] if p["t"] == "text") or "done"})
                pictures += [self._part(p) for p in r["parts"] if p["t"] == "image"]
            if pictures:
                out.append({"role": "user", "content": [{"type": "text", "text": "The picture requested by the tool call:"}] + pictures})
            return out
        raw = m.get("raw") or {}
        a = {"role": "assistant", "content": m.get("text") or None}
        if raw.get("kind") == self.name and raw.get("model") == self.model and raw.get("tool_calls"):
            a["tool_calls"] = raw["tool_calls"]                 # verbatim: Gemini attaches signatures that must come back
        elif m.get("calls"):
            a["tool_calls"] = [{"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": json.dumps(c["args"])}} for c in m["calls"]]
        if a["content"] is None and "tool_calls" not in a:
            a["content"] = " "
        return [a]

    def stream(self, system, messages, tools, max_tokens=4096):
        while True:
            try:
                r = self.link.open("POST", "/chat/completions", self._headers(), self.body(system, messages, tools, max_tokens), self.link.patience)
                break
            except HttpError as e:
                if e.status not in (400, 404, 422) or not self._adapt(e.message):
                    raise
        text, raw, reason, usage = [], [], "stop", {}
        for _, ev in events(r):
            if ev.get("error"):
                e = ev["error"]
                raise HttpError(int(e.get("code") or 500) if str(e.get("code", "")).isdigit() else 500, str(e.get("message", "the stream failed")))
            usage = ev.get("usage") or usage
            for ch in ev.get("choices") or ():
                d = ch.get("delta") or {}
                if d.get("content"):
                    text.append(d["content"])
                    yield Text(d["content"])
                for tc in d.get("tool_calls") or ():
                    self._merge(raw, tc)
                reason = ch.get("finish_reason") or reason
        r.read()
        self.link.finish(r)
        calls = []
        for i, tc in enumerate(raw):
            f = tc.setdefault("function", {})
            tc["id"] = tc.get("id") or f"call_{i}"
            tc.setdefault("type", "function")
            tc.pop("index", None)
            args, bad = {}, ""
            try:
                args = json.loads(f.get("arguments") or "{}")
            except ValueError:
                bad = "the tool arguments were cut off"
                f["arguments"] = "{}"
            f.setdefault("arguments", "{}")
            calls.append(Call(tc["id"], f.get("name", ""), args if isinstance(args, dict) else {}, bad))
        yield from calls
        why = "tools" if calls else {"length": "length", "content_filter": "refused"}.get(reason, "end")
        yield Done(why, {"role": "assistant", "text": "".join(text), "calls": [{"id": c.id, "name": c.name, "args": c.args} for c in calls],
                         "raw": {"kind": self.name, "model": self.model, "tool_calls": raw}}, usage)

    @staticmethod
    def _merge(acc: list, tc: dict):
        """Adds one streamed fragment. Servers differ: some number the calls, some only send a new id."""
        i = tc.get("index")
        if i is None or (tc.get("id") and i < len(acc) and acc[i].get("id") not in (None, "", tc["id"])):
            i = len(acc) if tc.get("id") and not any(a.get("id") == tc["id"] for a in acc) else max(0, len(acc) - 1)
        while len(acc) <= i:
            acc.append({})
        a = acc[i]
        for k, v in tc.items():
            if k == "function":
                f = a.setdefault("function", {})
                for fk, fv in v.items():
                    f[fk] = f.get(fk, "") + fv if fk == "arguments" and isinstance(fv, str) else (fv or f.get(fk, ""))
            elif v not in (None, ""):
                a[k] = v

    def _adapt(self, message: str) -> bool:
        m = message.lower()
        for feature, words in (("effort", ("reasoning_effort", "reasoning effort", "thinking")), ("limit", ("max_tokens", "max_completion_tokens")),
                               ("tools", ("does not support tools", "tools is not supported", "tool use", "function calling", "tools are not supported"))):
            if feature not in self._dropped and any(w in m for w in words):
                self._dropped.add(feature)
                return True
        return False
