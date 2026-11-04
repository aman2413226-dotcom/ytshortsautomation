"""
script/ollama_client.py
Groq cloud LLM client — drop-in replacement for a local Ollama setup.
Uses the official `groq` Python package.

Free tier limits (as of 2024):
  - llama3-8b-8192  : 30 req/min, 14,400 req/day
  - llama3-70b-8192 : 30 req/min,  14,400 req/day
  - mixtral-8x7b    : 30 req/min,  14,400 req/day

Usage:
    from script.ollama_client import LLMClient
    client = LLMClient()
    response = client.chat("Write a catchy YouTube title for Elden Ring DLC")
"""

import time
from typing import Optional
from groq import Groq, RateLimitError, APIStatusError

from core.config import cfg
from core.logger import get_logger

log = get_logger(__name__)


class LLMClient:
    """
    Thin wrapper around the Groq API.
    Handles retries, rate-limit back-off, and error logging.
    """

    # Available free Groq models (pick one in config.yaml or .env)
    AVAILABLE_MODELS = [
        "llama3-8b-8192",       # fastest, 8K context  ← default
        "llama3-70b-8192",      # smarter, same context
        "mixtral-8x7b-32768",   # 32K context, good for long prompts
        "gemma2-9b-it",         # Google Gemma, instruction-tuned
    ]

    def __init__(self):
        if not cfg.groq_api_key:
            raise EnvironmentError(
                "GROQ_API_KEY is not set. "
                "Get a free key at https://console.groq.com and add it to .env"
            )
        self._client = Groq(api_key=cfg.groq_api_key)
        self.model = cfg.groq_model
        log.info("LLMClient ready — model: %s", self.model)

    def chat(
        self,
        prompt: str,
        system: str = "You are a creative YouTube Shorts content writer specialising in gaming.",
        max_retries: int = 3,
        retry_delay: float = 5.0,
    ) -> str:
        """
        Send a prompt and return the text response.
        Retries up to `max_retries` times on rate-limit errors.
        """
        messages = [
            {"role": "system", "content": system},
            {"role": "user",   "content": prompt},
        ]

        for attempt in range(1, max_retries + 1):
            try:
                log.debug("LLM request (attempt %d): %.80s…", attempt, prompt)
                response = self._client.chat.completions.create(
                    model=self.model,
                    messages=messages,
                    temperature=cfg.groq_temperature,
                    max_tokens=cfg.groq_max_tokens,
                    timeout=cfg.groq_timeout,
                )
                text = response.choices[0].message.content.strip()
                log.debug("LLM response: %.120s…", text)
                return text

            except RateLimitError:
                wait = retry_delay * attempt
                log.warning(
                    "Groq rate limit hit (attempt %d/%d). Waiting %.0fs…",
                    attempt, max_retries, wait,
                )
                time.sleep(wait)

            except APIStatusError as e:
                log.error("Groq API error: %s", e)
                raise

        raise RuntimeError(
            f"LLM request failed after {max_retries} retries (rate limit)."
        )

    def chat_structured(
        self,
        prompt: str,
        system: Optional[str] = None,
    ) -> list[str]:
        """
        Returns the response split into a list of non-empty lines.
        Useful when asking for numbered options (e.g. 3 title ideas).
        """
        sys_msg = system or (
            "You are a creative YouTube Shorts writer for gaming. "
            "Reply with ONLY the requested items, one per line, no extra text."
        )
        raw = self.chat(prompt, system=sys_msg)
        lines = [
            line.lstrip("0123456789.-) ").strip()
            for line in raw.splitlines()
            if line.strip()
        ]
        return lines


# ── Module-level convenience singleton ───────────────────────────────────────
_client: Optional[LLMClient] = None


def get_client() -> LLMClient:
    """Return (and lazily create) the shared LLMClient instance."""
    global _client
    if _client is None:
        _client = LLMClient()
    return _client
