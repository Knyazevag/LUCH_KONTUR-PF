"""Localhost-only Ollama client: chat qwen3:14b-q4_K_M, embeddings bge-m3."""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request

_THINK_BLOCK = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)

OLLAMA = "http://127.0.0.1:11434"
CHAT_MODEL = "qwen3:14b-q4_K_M"
EMBED_MODEL = "bge-m3"

SHORT_NUM_CTX = 8192
# Measured on RTX A4000 with qwen3:14b-q4_K_M loaded: 40960 left ~1200 MiB free.
ARTICLE_NUM_CTX = 40960
ARTICLE_NUM_PREDICT = 16384


class OllamaError(RuntimeError):
    pass


def _post(path: str, payload: dict, timeout: int) -> dict:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        OLLAMA + path,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.URLError as exc:
        raise OllamaError(f"Ollama недоступна на {OLLAMA}: {exc}") from exc


def embed(text: str) -> list[float]:
    payload = {
        "model": EMBED_MODEL,
        "input": text,
        "options": {"num_gpu": 0},
    }
    data = _post("/api/embed", payload, timeout=120)
    vectors = data.get("embeddings")
    if vectors and isinstance(vectors, list) and vectors[0]:
        return [float(x) for x in vectors[0]]
    single = data.get("embedding")
    if single:
        return [float(x) for x in single]
    data = _post("/api/embeddings", {"model": EMBED_MODEL, "prompt": text, "options": {"num_gpu": 0}}, timeout=120)
    single = data.get("embedding")
    if not single:
        raise OllamaError("Пустой ответ эмбеддингов от Ollama")
    return [float(x) for x in single]


def strip_hidden_reasoning(text: str) -> str:
    cleaned = _THINK_BLOCK.sub("", text or "")
    cleaned = re.sub(r"</?think>", "", cleaned, flags=re.IGNORECASE)
    return cleaned.strip()


def chat(
    system: str,
    user: str,
    think: bool = False,
    *,
    num_ctx: int = SHORT_NUM_CTX,
    num_predict: int | None = None,
    timeout: int | None = None,
) -> dict:
    options: dict = {"num_ctx": int(num_ctx), "temperature": 0.3}
    if num_predict is not None:
        options["num_predict"] = int(num_predict)
    payload = {
        "model": CHAT_MODEL,
        "stream": False,
        "think": bool(think),
        "keep_alive": "1h",
        "options": options,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
    }
    if timeout is None:
        timeout = 900 if num_predict else (600 if think else 300)
    data = _post("/api/chat", payload, timeout=timeout)
    message = data.get("message") or {}
    content = strip_hidden_reasoning(message.get("content") or "")
    if not content:
        raise OllamaError("Пустой ответ модели")
    return {
        "content": content,
        "done_reason": data.get("done_reason"),
        "eval_count": data.get("eval_count"),
        "prompt_eval_count": data.get("prompt_eval_count"),
        "num_ctx": int(num_ctx),
        "num_predict": num_predict,
    }
