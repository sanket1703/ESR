"""Bring-your-own-key LLM access for the Explainer stage.

Any provider that exposes an OpenAI-compatible /chat/completions endpoint
(OpenAI itself, NVIDIA NIM, Gemini's OpenAI-compat layer, Groq, a local
vLLM/Ollama server, ...) can be used by pointing PRESETS/base_url at it.
Anthropic uses its native SDK because that's what the rest of the thesis
pipeline (src/09_agentic_pipeline.py) already depends on.

The API key is never written to disk or logged: it lives only for the
duration of one call_llm_json() invocation.
"""
import json
import re

import requests

PRESETS = {
    "anthropic": {"label": "Anthropic (Claude)", "kind": "anthropic", "base_url": None,
                  "default_model": "claude-opus-5"},
    "openai": {"label": "OpenAI", "kind": "openai_compat", "base_url": "https://api.openai.com/v1",
               "default_model": "gpt-4o-mini"},
    "gemini": {"label": "Google Gemini", "kind": "openai_compat",
               "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
               "default_model": "gemini-2.0-flash"},
    "nvidia": {"label": "NVIDIA NIM", "kind": "openai_compat", "base_url": "https://integrate.api.nvidia.com/v1",
               "default_model": "meta/llama-3.1-70b-instruct"},
    "custom": {"label": "Custom (OpenAI-compatible endpoint)", "kind": "openai_compat", "base_url": None,
               "default_model": None},
}

_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.I | re.M)


def strip_code_fences(text: str) -> str:
    return _FENCE.sub("", text.strip()).strip()


class LLMError(RuntimeError):
    pass


def call_llm_json(provider: str, api_key: str, system: str, user: str, model: str | None = None,
                   base_url: str | None = None, max_tokens: int = 8000) -> str:
    """Call the given provider and return the raw text response (expected to be a JSON object)."""
    if provider not in PRESETS:
        raise LLMError(f"Unknown provider '{provider}'")
    preset = PRESETS[provider]
    model = model or preset["default_model"]
    if not model:
        raise LLMError("A model name is required for this provider")
    if not api_key:
        raise LLMError("No API key supplied")

    if preset["kind"] == "anthropic":
        import anthropic
        client = anthropic.Anthropic(api_key=api_key, timeout=90)
        try:
            resp = client.messages.create(model=model, max_tokens=max_tokens, system=system,
                                           messages=[{"role": "user", "content": user}])
        except anthropic.APIError as e:  # bad key, unknown model, network failure, ...
            raise LLMError(f"{provider} error: {e}") from e
        return "".join(b.text for b in resp.content if b.type == "text")

    url = (base_url or preset["base_url"] or "").rstrip("/")
    if not url:
        raise LLMError("A base_url is required for a custom provider")
    payload = {"model": model, "temperature": 0.2, "max_tokens": max_tokens,
               "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}

    def post(body):
        try:
            r = requests.post(f"{url}/chat/completions", headers=headers, json=body, timeout=90)
        except requests.RequestException as e:  # unreachable host, bad URL, timeout
            raise LLMError(f"Could not reach {provider} endpoint {url}: {e.__class__.__name__}") from e
        if r.status_code >= 400:
            raise LLMError(f"{provider} error {r.status_code}: {r.text[:500]}")
        try:
            return r.json()
        except ValueError as e:
            raise LLMError(f"{provider} returned a non-JSON response") from e

    try:
        data = post({**payload, "response_format": {"type": "json_object"}})
    except LLMError:
        data = post(payload)  # some OpenAI-compatible servers reject response_format
    try:
        return data["choices"][0]["message"]["content"]
    except (KeyError, IndexError) as e:
        raise LLMError(f"Unexpected response shape from {provider}: {json.dumps(data)[:500]}") from e
