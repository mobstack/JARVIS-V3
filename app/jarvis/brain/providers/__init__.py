"""AI providers. To add one, write a class with stream() and check() and list it in PRESETS."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Text:
    text: str


@dataclass
class Status:
    text: str


@dataclass
class Call:
    id: str
    name: str
    args: dict
    bad: str = ""                       # set when the arguments were not valid JSON


@dataclass
class Done:
    reason: str                         # end | tools | length | refused | continue
    message: dict = field(default_factory=dict)      # the assistant message to keep in the conversation
    usage: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Preset:
    label: str
    kind: str                           # which adapter: "anthropic" or "openai"
    base_url: str
    model: str
    models: tuple = ()
    key_url: str = ""
    needs_key: bool = True
    company: str = ""                   # who receives screenshots, shown to the user
    quirks: tuple = ()
    caution: str = ""                   # what to know before sending this service anything private


PRESETS: dict[str, Preset] = {
    "anthropic": Preset("Claude (Anthropic)", "anthropic", "https://api.anthropic.com", "claude-haiku-5-5",
                        ("claude-haiku-5-5", "claude-sonnet-5-6", "claude-opus-5-6"), "https://platform.claude.com/settings/keys", True, "Claude"),
    "gemini": Preset("Gemini (Google)", "openai", "https://generativelanguage.googleapis.com/v1beta/openai", "gemini-3.8-flash",
                     ("gemini-3.8-flash", "gemini-3.1-flash-lite"), "https://aistudio.google.com/apikey", True, "Google", ("effort",),
                     "On Google's free quota, reviewers may read what you send, and Google may use it to improve its products."),
    "openai": Preset("ChatGPT models (OpenAI)", "openai", "https://api.openai.com/v1", "gpt-6-luna",
                     ("gpt-6-luna", "gpt-6.1-terra"), "https://platform.openai.com/api-keys", True, "OpenAI", ("completion_tokens", "no_reasoning")),
    "openrouter": Preset("OpenRouter", "openai", "https://openrouter.ai/api/v1", "anthropic/claude-haiku-5.5", (), "https://openrouter.ai/keys", True, "OpenRouter"),
    "ollama": Preset("Ollama (on this PC)", "openai", "http://127.0.0.1:11434/v1", "qwen3-vl:4b", (), "https://ollama.com/download", False, ""),
    "custom": Preset("Other (OpenAI-compatible)", "openai", "https://", "", (), "", True, "your provider"),
}


def create(name: str, base_url: str, model: str, key: str, effort: str = "low", web_search: bool = True):
    p = PRESETS.get(name) or PRESETS["custom"]
    base, model = base_url or p.base_url, model or p.model
    if name in ("anthropic", "gemini", "openai"):                    # "Gemini 3.1 Flash-Lite" means gemini-3.1-flash-lite
        model = "-".join(model.lower().split())
        if name == "anthropic":
            model = model.replace(".", "-")
    if p.kind == "anthropic":
        from .anthropic import Anthropic
        provider = Anthropic(base, model, key, effort, web_search)
    else:
        from .openai_compat import OpenAICompatible
        provider = OpenAICompatible(base, model, key, effort, p.quirks)
    if name not in ("ollama", "custom"):                             # those may have to load a model first
        provider.link.patience = 8 if effort == "low" else 75        # a quick model that is silent for longer has usually lost the request
    return provider
