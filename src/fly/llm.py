"""LLM access. OpenAI and local Ollama share one client: Ollama speaks the OpenAI API at /v1."""

from __future__ import annotations

from openai import OpenAI

from . import secrets
from .config import Settings


def client(settings: Settings, provider: str | None = None) -> OpenAI:
    provider = provider or settings.llm_provider
    cfg = settings.llm(provider)
    api_key = secrets.get("openai", "api_key") if provider == "openai" else "ollama"
    return OpenAI(base_url=cfg["base_url"], api_key=api_key)


def chat(settings: Settings, messages: list[dict], role: str = "worker",
         provider: str | None = None, **kwargs) -> str:
    """role: 'planner' (strong model, decisions) or 'worker' (cheap model, extraction)."""
    provider = provider or settings.llm_provider
    model = settings.llm(provider)[f"{role}_model"]
    resp = client(settings, provider).chat.completions.create(model=model, messages=messages, **kwargs)
    return resp.choices[0].message.content or ""


def chat_json(settings: Settings, system: str, user: str, role: str = "worker",
              provider: str | None = None) -> dict:
    """Chat that must return a JSON object. Falls back to local Ollama if OpenAI fails."""
    import json
    msgs = [{"role": "system", "content": system + "\nRespond with a single JSON object only."},
            {"role": "user", "content": user}]
    try:
        out = chat(settings, msgs, role=role, provider=provider,
                   response_format={"type": "json_object"})
    except Exception:
        if (provider or settings.llm_provider) == "ollama":
            raise
        out = chat(settings, msgs, role=role, provider="ollama", response_format={"type": "json_object"})
    return json.loads(out)


def research(settings: Settings, question: str, schema_hint: str) -> dict:
    """Web research with OpenAI's built-in web_search tool. Returns parsed JSON + cited URLs."""
    import json
    import re
    c = client(settings, "openai")
    model = settings.llm("openai")["planner_model"]
    resp = c.responses.create(
        model=model, tools=[{"type": "web_search"}],
        input=(f"{question}\n\nAnswer ONLY with a JSON object of this shape:\n{schema_hint}\n"
               "Include a source URL for every fact. Use 'null' when unsure; never guess prices."),
    )
    text = resp.output_text
    m = re.search(r"\{.*\}", text, re.DOTALL)
    return json.loads(m.group(0)) if m else {"raw": text}
