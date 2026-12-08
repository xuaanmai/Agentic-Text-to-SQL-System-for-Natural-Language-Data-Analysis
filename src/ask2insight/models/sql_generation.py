"""Arctic Text-to-SQL client and SQL extraction utilities."""

from __future__ import annotations

import re
from collections import deque
from typing import Any

import httpx

from ask2insight.config import ArcticConfig


def extract_sql(raw_output: str) -> str:
    """Extract clean SQL from raw model output (stripping <think> and markdown fences)."""
    cleaned = re.sub(
        r"<think>.*?</think>",
        "",
        raw_output,
        flags=re.DOTALL | re.IGNORECASE,
    ).strip()

    fences = re.findall(
        r"```(?:sql)?\s*(.*?)```",
        cleaned,
        flags=re.DOTALL | re.IGNORECASE,
    )
    if fences:
        sql = fences[-1]
    else:
        matches = list(re.finditer(r"\b(WITH|SELECT)\b", cleaned, flags=re.IGNORECASE))
        sql = cleaned[matches[-1].start() :] if matches else cleaned

    return sql.strip().rstrip(";").strip()


class ArcticClient:
    """Client for Arctic-Text2SQL supporting vLLM, HuggingFace, and mock backends."""

    def __init__(
        self,
        config: ArcticConfig | None = None,
        *,
        backend: str | None = None,
        mock_responses: list[str] | dict[str, str] | None = None,
    ) -> None:
        self.config = config or ArcticConfig()
        self.backend = (backend or self.config.backend).lower()

        self._mock_queue: deque[str] = deque()
        self._mock_map: dict[str, str] = {}
        if isinstance(mock_responses, list):
            self._mock_queue.extend(mock_responses)
        elif isinstance(mock_responses, dict):
            self._mock_map.update(mock_responses)

        self._hf_tokenizer: Any = None
        self._hf_model: Any = None

    def generate(
        self,
        prompt: str,
        temperature: float = 0.0,
        max_tokens: int = 1024,
    ) -> tuple[str, str]:
        """Generate SQL from a prompt and return `(clean_sql, raw_output)`."""
        if self.backend == "vllm":
            raw_output = self._call_vllm(prompt, temperature=temperature, max_tokens=max_tokens)
        elif self.backend == "huggingface":
            raw_output = self._call_huggingface(
                prompt, temperature=temperature, max_tokens=max_tokens
            )
        elif self.backend == "mock":
            raw_output = self._call_mock(prompt)
        else:
            raise ValueError(f"Unsupported Arctic backend: {self.backend}")

        return extract_sql(raw_output), raw_output

    def _call_vllm(self, prompt: str, temperature: float, max_tokens: int) -> str:
        base = self.config.base_url.rstrip("/")
        url = f"{base}/chat/completions" if base.endswith("/v1") else f"{base}/v1/chat/completions"

        payload = {
            "model": self.config.model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        response = httpx.post(url, json=payload, timeout=self.config.timeout_seconds)
        response.raise_for_status()
        data = response.json()
        return str(data["choices"][0]["message"]["content"])

    def _call_huggingface(self, prompt: str, temperature: float, max_tokens: int) -> str:
        if self._hf_model is None or self._hf_tokenizer is None:
            from transformers import AutoModelForCausalLM, AutoTokenizer

            self._hf_tokenizer = AutoTokenizer.from_pretrained(self.config.model)
            self._hf_model = AutoModelForCausalLM.from_pretrained(
                self.config.model,
                device_map="auto",
            )

        inputs = self._hf_tokenizer(prompt, return_tensors="pt")
        if hasattr(self._hf_model, "device"):
            inputs = inputs.to(self._hf_model.device)

        gen_kwargs: dict[str, Any] = {
            "max_new_tokens": max_tokens,
            "do_sample": temperature > 0.0,
        }
        if temperature > 0.0:
            gen_kwargs["temperature"] = temperature

        output_ids = self._hf_model.generate(**inputs, **gen_kwargs)
        input_len = inputs["input_ids"].shape[1]
        generated_ids = output_ids[0][input_len:]
        return str(self._hf_tokenizer.decode(generated_ids, skip_special_tokens=True))

    def _call_mock(self, prompt: str) -> str:
        if self._mock_queue:
            return self._mock_queue.popleft()

        prompt_lower = prompt.lower()
        for key, response in self._mock_map.items():
            if key != "default" and key.lower() in prompt_lower:
                return response

        return self._mock_map.get("default", "SELECT 1")
