"""Anbindung an das lokale Modell (llama.cpp, OpenAI-kompatibel). Daten verlassen den Rechner nicht."""
import json
import os

import httpx

URL = os.environ.get("LLM_URL", "").rstrip("/")
MODEL = os.environ.get("LLM_MODEL", "") or "local"

# Nur für die Sprüche in den Meldungen (pushes.joke)
JOKE_URL = os.environ.get("JOKE_URL", "").rstrip("/") or URL
JOKE_MODEL = os.environ.get("JOKE_MODEL", "") or MODEL

THINK_TOKENS = 8000


class LLMError(RuntimeError):
    pass


def ask_json(system: str, user: str, schema: dict, max_tokens: int = 8000, temperature: float = 0, timeout: float = 300, think: bool = True, effort: str = "high", url: str = "", model: str = "") -> dict:
    """Qwen denkt immer zuerst nach (genauer), ausser bei reiner Abschreibarbeit. max_tokens gilt für die Antwort allein."""
    if not URL:
        raise LLMError("Kein Sprachmodell eingerichtet (LLM_URL in .env)")
    body = {
        "model": model or MODEL, "temperature": max(temperature, 0.2) if think else temperature, "max_tokens": max_tokens + (THINK_TOKENS if think else 0),
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "chat_template_kwargs": {"enable_thinking": True, "reasoning_effort": effort} if think else {"enable_thinking": False},
        "response_format": {"type": "json_schema", "json_schema": {"name": "out", "schema": schema}},
    }
    try:
        r = httpx.post(f"{url or URL}/chat/completions", json=body, timeout=httpx.Timeout(timeout, connect=5))
        r.raise_for_status()
        choice = r.json()["choices"][0]
        if choice["finish_reason"] == "length":
            raise LLMError("Antwort des Modells wurde abgeschnitten")
        return json.loads(choice["message"]["content"])
    except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError) as e:
        raise LLMError(f"Lokales Modell nicht nutzbar: {type(e).__name__}") from e


def categorize(merchants: list[str], categories: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for start in range(0, len(merchants), 40):
        chunk = merchants[start:start + 40]
        schema = {"type": "object", "required": ["items"], "properties": {"items": {
            "type": "array", "items": {"type": "object", "required": ["nr", "category"], "properties": {
                "nr": {"type": "integer"}, "category": {"type": "string", "enum": categories}}}}}}
        res = ask_json(
            "Du ordnest Kreditkartenbuchungen einer Schweizer Familie je genau einer Budgetkategorie zu. "
            "Nutze dein Wissen über den Händler und die Branche, falls sie in Klammern steht, und wähle die am besten passende Kategorie. "
            "Online-Shops nach ihrem Hauptsortiment einordnen, Supermärkte als Lebensmittel, "
            "Streaming und Software als Abos. Sonstiges nur, wenn wirklich nichts passt. "
            f"Gib für jede Nummer einen Eintrag zurück.\n\nKategorien: {'; '.join(categories)}",
            "\n".join(f"{i}: {m}" for i, m in enumerate(chunk)), schema)
        for it in res.get("items", []):
            if 0 <= it["nr"] < len(chunk):
                out[chunk[it["nr"]]] = it["category"]
    return out
