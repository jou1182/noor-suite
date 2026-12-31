"""Pluggable AI provider (owner request, 2026-12-30): none, a local model, or a cloud API.

* ``local``: LM Studio or Ollama through their OpenAI-compatible endpoint
  (for example http://127.0.0.1:1234/v1 or http://127.0.0.1:11434/v1). Booklets stay on
  the machine that runs Al-Noor.
* ``cloud``: any OpenAI-compatible endpoint with an API key (OpenAI, OpenRouter, Anthropic's
  compatible endpoint, ...). The booklet text leaves the machine; the page says so.

The settings live in ``ai_provider.json`` in the data folder, readable by the service user
only. The key is never rendered back, logged, or put in a URL. Nothing calls the provider
unless the owner presses a button: there is no background traffic and no paid call by default.
AI output is always shown as a suggestion with its model name; rules-based analysis and the
human decisions stay the record.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

FILENAME = "ai_provider.json"
MODES = ("none", "local", "cloud")
MODE_LABELS = {"none": "بدون ذكاء اصطناعي", "local": "نموذج محلي (LM Studio أو Ollama)",
               "cloud": "مزود سحابي بمفتاح API"}
PRESETS = {
    "lmstudio": ("local", "http://127.0.0.1:1234/v1"),
    "ollama": ("local", "http://127.0.0.1:11434/v1"),
    "openai": ("cloud", "https://api.openai.com/v1"),
    "openrouter": ("cloud", "https://openrouter.ai/api/v1"),
    "anthropic": ("cloud", "https://api.anthropic.com/v1"),
}
TIMEOUT = 60
MAX_TEXT = 14000
OUT_TOKENS_GUESS = 2000          # a requirements summary rarely runs past this
DEFAULT_CAP_USD = 2.0            # per-call ceiling, the same as the review launcher's run cap


class ProviderError(Exception):
    """A readable reason, safe to show to the owner (never holds the key)."""


def _path(data_dir) -> Path:
    return Path(data_dir) / FILENAME


def load(data_dir) -> dict:
    try:
        data = json.loads(_path(data_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"mode": "none"}
    return data if isinstance(data, dict) and data.get("mode") in MODES else {"mode": "none"}


def public_view(settings: dict) -> dict:
    key = settings.get("api_key") or ""
    return {"mode": settings.get("mode", "none"), "base_url": settings.get("base_url", ""),
            "model": settings.get("model", ""), "has_key": bool(key),
            "key_hint": ("…" + key[-4:]) if len(key) >= 8 else "",
            "label": MODE_LABELS.get(settings.get("mode", "none"), ""),
            "price_in": settings.get("price_in", 0.0), "price_out": settings.get("price_out", 0.0),
            "cost_cap": settings.get("cost_cap", DEFAULT_CAP_USD)}


def _num(value, default: float, top: float) -> float:
    try:
        n = float(value)
    except (TypeError, ValueError):
        return default
    return n if 0 <= n <= top else default


def parse_prices(form) -> dict:
    """USD per million tokens in and out, and the per-call cap, from the owner's form."""
    return {"price_in": _num(form.get("price_in"), 0.0, 1000), "price_out": _num(form.get("price_out"), 0.0, 1000),
            "cost_cap": _num(form.get("cost_cap"), DEFAULT_CAP_USD, 100)}


def _prompt(booklet_text: str) -> str:
    return ("أنت مهندس عروض فنية سعودي. اقرأ نص الكراسة التالي واستخرج المتطلبات الفنية التي يجب أن"
            " يغطيها العرض الفني، في نقاط قصيرة بالعربية، وبعد كل نقطة رقم الفقرة أو العنوان كما ورد."
            " لا تضف أي متطلب غير موجود في النص، وإذا لم تجد شيئًا فقل ذلك.\n\n" + booklet_text[:MAX_TEXT])


def estimate(settings: dict, booklet_text: str) -> dict:
    """Tokens and dollars before the call, from the real text; local models cost nothing."""
    from .booklet import estimate_tokens
    tokens_in = estimate_tokens(_prompt(booklet_text))
    local = settings.get("mode") == "local"
    pin = 0.0 if local else float(settings.get("price_in") or 0)
    pout = 0.0 if local else float(settings.get("price_out") or 0)
    cost = (tokens_in * pin + OUT_TOKENS_GUESS * pout) / 1e6
    return {"tokens_in": tokens_in, "tokens_out": OUT_TOKENS_GUESS, "usd": round(cost, 4),
            "cap": float(settings.get("cost_cap", DEFAULT_CAP_USD)), "priced": local or bool(pin or pout),
            "cut": len(booklet_text) > MAX_TEXT}


def validate(mode: str, base_url: str, model: str) -> str | None:
    if mode not in MODES:
        return "اختار نوع المزود."
    if mode == "none":
        return None
    parsed = urlparse(base_url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return "عنوان الخدمة لازم يبدأ بـ http:// أو https://"
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        return "عنوان الخدمة ما ينفعش يكون فيه اسم مستخدم أو باراميترات."
    if mode == "cloud" and parsed.scheme != "https":
        return "المزود السحابي لازم يكون https."
    if not model or len(model) > 120 or any(ch in model for ch in "\r\n<>"):
        return "اكتب اسم النموذج (مثال: qwen2.5:14b أو gpt-4.1-mini)."
    return None


def save(data_dir, settings: dict) -> None:
    path = _path(data_dir)
    tmp = path.with_suffix(".tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(settings, handle, ensure_ascii=False)
    os.replace(tmp, path)


def _request(settings: dict, path: str, body: dict | None = None) -> dict:
    url = settings["base_url"].rstrip("/") + path
    headers = {"Content-Type": "application/json", "User-Agent": "noor-suite"}
    if settings.get("api_key"):
        headers["Authorization"] = "Bearer " + settings["api_key"]
        if "anthropic.com" in (urlparse(url).hostname or ""):
            headers["x-api-key"] = settings["api_key"]
            headers["anthropic-version"] = "2023-06-01"
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method="POST" if data else "GET")  # noqa: S310
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:  # noqa: S310 - owner-set URL
            return json.loads(resp.read(2_000_000).decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise ProviderError(f"المزود رد بخطأ {exc.code}.") from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise ProviderError("مقدرتش أوصل لعنوان الخدمة من السيرفر.") from None
    except ValueError:
        raise ProviderError("رد المزود مش مفهوم.") from None


def test(settings: dict) -> str:
    if settings.get("mode", "none") == "none":
        raise ProviderError("مفيش مزود مختار.")
    data = _request(settings, "/models")
    names = [m.get("id") for m in data.get("data", []) if isinstance(m, dict)][:5]
    return "الاتصال شغال" + (f"، والنماذج المتاحة: {'، '.join(map(str, names))}" if names else ".")


def summarize_requirements(settings: dict, booklet_text: str) -> tuple[str, dict]:
    """The requirements summary and its run record (estimate before, actual usage after).

    The call is refused before any spending when the estimate passes the owner's cap.
    """
    if settings.get("mode", "none") == "none":
        raise ProviderError("اختار مزود الذكاء الاصطناعي الأول من الإعدادات.")
    est = estimate(settings, booklet_text)
    if est["usd"] > est["cap"]:
        raise ProviderError(f"التكلفة المتوقعة {est['usd']:.2f}$ أكبر من السقف {est['cap']:.2f}$، فمتصرفش حاجة."
                            " ارفع السقف من إعدادات المزود لو عايز تكمل.")
    data = _request(settings, "/chat/completions", {
        "model": settings["model"], "temperature": 0.1,
        "messages": [{"role": "user", "content": _prompt(booklet_text)}]})
    try:
        text = str(data["choices"][0]["message"]["content"]).strip()[:8000]
    except (KeyError, IndexError, TypeError):
        raise ProviderError("رد المزود مش بالشكل المتوقع.") from None
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    tin = int(usage.get("prompt_tokens") or est["tokens_in"])
    tout = int(usage.get("completion_tokens") or est["tokens_out"])
    local = settings.get("mode") == "local"
    usd = 0.0 if local else (tin * float(settings.get("price_in") or 0) + tout * float(settings.get("price_out") or 0)) / 1e6
    return text, {"tokens_in": tin, "tokens_out": tout, "usd": round(usd, 4), "measured": bool(usage),
                  "estimate_usd": est["usd"]}
