"""Local LLM of the AI regime pilot (owner prompt 2026-12-22: 100 % local and free): Ollama's /api/chat on the Windows
host, model AI_PILOT_OLLAMA_MODEL (qwen2.5:7b, 5.2 GB of the RTX 3070's 8 GB). keep_alive 2 min frees the VRAM after
each run. Any failure raises LLMError, never half an answer.

The answer is held to the JSON schema (Ollama's `format`): measured 2026-12-22 on a real run's context, plain
format "json" left out risk_multiplier on 5 symbols of 5."""
import asyncio
import json
import logging
from typing import Any, Dict, List, Tuple

import aiohttp

from config.settings import get_settings

logger = logging.getLogger(__name__)
TIMEOUT_S = 60
LOAD_TIMEOUT_S = 180   # the first load after a reboot read 4.7 GB from disk in 48 s; later ones take ~3 s
NUM_CTX = 8192         # a run's context is ~2 200 tokens; Ollama would cut a longer prompt silently


class LLMError(RuntimeError):
    pass


async def chat_json(messages: List[Dict[str, str]], schema: Dict[str, Any]) -> Tuple[Dict[str, Any], str]:
    """(the JSON object answered, the model that answered)."""
    s = get_settings()
    url, model = s.ai_pilot_ollama_url.rstrip("/") + "/api/chat", s.ai_pilot_ollama_model
    body = {"model": model, "messages": messages, "format": schema, "stream": False, "keep_alive": "2m",
            "options": {"temperature": 0, "num_ctx": NUM_CTX}}
    try:
        async with aiohttp.ClientSession() as session:
            # empty messages = load the model only, so the 60 s are the answer's alone
            async with session.post(url, json={"model": model, "messages": [], "keep_alive": "2m"},
                                    timeout=aiohttp.ClientTimeout(total=LOAD_TIMEOUT_S)) as resp:
                if resp.status != 200:
                    raise LLMError(f"load: HTTP {resp.status}: {(await resp.text())[:200]}")
            async with session.post(url, json=body, timeout=aiohttp.ClientTimeout(total=TIMEOUT_S)) as resp:
                text = await resp.text()
                if resp.status != 200:
                    raise LLMError(f"HTTP {resp.status}: {text[:200]}")
        data = json.loads(text)
        if data.get("prompt_eval_count", 0) + data.get("eval_count", 0) >= NUM_CTX:
            raise LLMError("context window full, the prompt or the answer was cut")
        answer = json.loads(data["message"]["content"])
        if not isinstance(answer, dict):
            raise LLMError("the answer is not a JSON object")
        return answer, str(data.get("model") or model)
    except (aiohttp.ClientError, asyncio.TimeoutError, LLMError, ValueError, KeyError, TypeError) as e:
        logger.warning(f"[AI pilot] {model}: {e!r}"[:300])
        raise LLMError(f"{model}: {e!r}"[:300]) from None
