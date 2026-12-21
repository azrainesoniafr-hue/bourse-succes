"""OpenAI-compatible chat client of the AI regime pilot: AI_PILOT_BASE_URL (e.g. https://host/v1), AI_PILOT_API_KEY and
AI_PILOT_MODEL from backend/.env. 30 s at most a call; any failure raises LLMError, never half an answer."""
import asyncio
import json
import logging
from typing import Any, Dict, List, Tuple

import aiohttp

from config.settings import get_settings

logger = logging.getLogger(__name__)
TIMEOUT_S = 30


class LLMError(RuntimeError):
    pass


async def chat_json(messages: List[Dict[str, str]], schema: Dict[str, Any]) -> Tuple[Dict[str, Any], str]:
    """(the JSON object answered, the model the API says answered). The models of AI_PILOT_MODEL are asked in turn."""
    s = get_settings()
    models = [m.strip() for m in s.ai_pilot_model.split(",") if m.strip()]
    if not (s.ai_pilot_base_url and s.ai_pilot_api_key and models):
        raise LLMError("AI_PILOT_BASE_URL, AI_PILOT_API_KEY or AI_PILOT_MODEL missing in backend/.env")
    url = s.ai_pilot_base_url.rstrip("/") + "/chat/completions"
    headers = {"Authorization": f"Bearer {s.ai_pilot_api_key}"}
    errors = []
    for model in models:
        body = {"model": model, "messages": messages,
                "response_format": {"type": "json_schema",
                                    "json_schema": {"name": "answer", "strict": True, "schema": schema}}}
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=TIMEOUT_S)) as session:
                async with session.post(url, json=body, headers=headers) as resp:
                    text = await resp.text()
                    if resp.status != 200:
                        raise LLMError(f"HTTP {resp.status}: {text[:200]}")
            data = json.loads(text)
            answer = json.loads(data["choices"][0]["message"]["content"])
            if not isinstance(answer, dict):
                raise LLMError("the answer is not a JSON object")
            return answer, str(data.get("model") or model)
        except (aiohttp.ClientError, asyncio.TimeoutError, LLMError, ValueError, KeyError, IndexError, TypeError) as e:
            errors.append(f"{model}: {e!r}".replace(s.ai_pilot_api_key, "***")[:300])
            logger.warning(f"[AI pilot] {errors[-1]}")
    raise LLMError("; ".join(errors))
