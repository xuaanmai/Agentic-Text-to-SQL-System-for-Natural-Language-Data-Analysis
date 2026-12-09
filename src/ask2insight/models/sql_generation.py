"""Arctic Text-to-SQL client and SQL extraction utilities."""

from __future__ import annotations

import math
import re
from collections import deque
from typing import Any

import httpx
from pydantic import BaseModel

from ask2insight.config import ArcticConfig


class SQLCandidate(BaseModel):
    """A single candidate SQL query with its raw output and generation probability."""

    sql: str
    raw_output: str
    probability: float = 0.0


def _normalize_backtick_identifiers(sql: str) -> str:
    """Convert SQLite/MySQL backtick identifiers (`col`) to DuckDB double quotes ("col")."""
    pattern = re.compile(r"('(?:[^']|'')*')|`([^`]+)`")

    def _replace(match: re.Match[str]) -> str:
        if match.group(1) is not None:
            return match.group(1)
        ident = match.group(2).replace('"', '""')
        return f'"{ident}"'

    return pattern.sub(_replace, sql)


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
        with_matches = list(
            re.finditer(
                r"\bWITH\b\s+[a-zA-Z_\"][a-zA-Z0-9_\"]*\s+AS\s*\(",
                cleaned,
                flags=re.IGNORECASE,
            )
        )
        if with_matches:
            sql = cleaned[with_matches[-1].start() :]
        else:
            select_matches = list(re.finditer(r"\bSELECT\b", cleaned, flags=re.IGNORECASE))
            sql = cleaned[select_matches[-1].start() :] if select_matches else cleaned

    return _normalize_backtick_identifiers(sql.strip().rstrip(";").strip())


def _extract_choice_probability(choice: dict[str, Any]) -> float:
    """Compute geometric-mean token probability from an OpenAI/vLLM choice logprobs object."""
    logprobs_obj = choice.get("logprobs")
    if not isinstance(logprobs_obj, dict):
        return 0.0
    content_lp = logprobs_obj.get("content")
    if not isinstance(content_lp, list) or not content_lp:
        return 0.0
    token_lps = [
        float(item["logprob"])
        for item in content_lp
        if isinstance(item, dict) and "logprob" in item
    ]
    if not token_lps:
        return 0.0
    mean_lp = sum(token_lps) / len(token_lps)
    return math.exp(mean_lp)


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
        system_prompt: str | None = None,
    ) -> tuple[str, str]:
        """Generate SQL from a prompt and return `(clean_sql, raw_output)`."""
        if self.backend == "vllm":
            raw_output = self._call_vllm(
                prompt,
                temperature=temperature,
                max_tokens=max_tokens,
                system_prompt=system_prompt,
            )
        elif self.backend == "huggingface":
            raw_output = self._call_huggingface(
                prompt,
                temperature=temperature,
                max_tokens=max_tokens,
                system_prompt=system_prompt,
            )
        elif self.backend == "mock":
            raw_output = self._call_mock(prompt)
        else:
            raise ValueError(f"Unsupported Arctic backend: {self.backend}")

        return extract_sql(raw_output), raw_output

    def generate_candidates(
        self,
        prompt: str,
        n: int | None = None,
        temperature: float | None = None,
        max_tokens: int = 1024,
        system_prompt: str | None = None,
    ) -> list[SQLCandidate]:
        """Generate up to `n` candidate SQL queries with generation probabilities."""
        num_candidates = self.config.num_candidates if n is None else n
        temp = self.config.temperature if temperature is None else temperature

        if num_candidates <= 1:
            sql, raw = self.generate(
                prompt,
                temperature=0.0,
                max_tokens=max_tokens,
                system_prompt=system_prompt,
            )
            return [SQLCandidate(sql=sql, raw_output=raw, probability=1.0)]

        if self.backend == "vllm":
            return self._call_vllm_candidates(
                prompt,
                n=num_candidates,
                temperature=temp,
                max_tokens=max_tokens,
                system_prompt=system_prompt,
            )
        if self.backend == "mock":
            return self._call_mock_candidates(prompt, n=num_candidates)

        candidates: list[SQLCandidate] = []
        for _ in range(num_candidates):
            sql, raw = self.generate(
                prompt,
                temperature=temp,
                max_tokens=max_tokens,
                system_prompt=system_prompt,
            )
            candidates.append(SQLCandidate(sql=sql, raw_output=raw, probability=0.0))
        return candidates

    def _build_messages(self, prompt: str, system_prompt: str | None) -> list[dict[str, str]]:
        messages: list[dict[str, str]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})
        return messages

    def _build_vllm_headers(self) -> dict[str, str]:
        headers: dict[str, str] = {}
        if self.config.api_key:
            headers["Authorization"] = f"Bearer {self.config.api_key}"
        return headers

    def _call_vllm_candidates(
        self,
        prompt: str,
        n: int,
        temperature: float,
        max_tokens: int,
        system_prompt: str | None = None,
    ) -> list[SQLCandidate]:
        base = self.config.base_url.rstrip("/")
        url = f"{base}/chat/completions" if base.endswith("/v1") else f"{base}/v1/chat/completions"
        payload = {
            "model": self.config.model,
            "messages": self._build_messages(prompt, system_prompt),
            "temperature": temperature,
            "max_tokens": max_tokens,
            "n": n,
            "logprobs": True,
        }
        response = httpx.post(
            url,
            json=payload,
            headers=self._build_vllm_headers(),
            timeout=self.config.timeout_seconds,
        )
        response.raise_for_status()
        data = response.json()

        candidates: list[SQLCandidate] = []
        for choice in data.get("choices", []):
            raw_output = str(choice["message"]["content"])
            prob = _extract_choice_probability(choice)
            candidates.append(
                SQLCandidate(
                    sql=extract_sql(raw_output),
                    raw_output=raw_output,
                    probability=prob,
                )
            )
        return candidates

    def _call_mock_candidates(self, prompt: str, n: int) -> list[SQLCandidate]:
        candidates: list[SQLCandidate] = []
        for idx in range(n):
            if self._mock_queue:
                raw_output = self._mock_queue.popleft()
            elif self._mock_map:
                raw_output = self._call_mock(prompt)
            else:
                break
            prob = round(1.0 / (idx + 1), 6)
            candidates.append(
                SQLCandidate(
                    sql=extract_sql(raw_output),
                    raw_output=raw_output,
                    probability=prob,
                )
            )
        if not candidates:
            raw_output = self._call_mock(prompt)
            candidates.append(
                SQLCandidate(sql=extract_sql(raw_output), raw_output=raw_output, probability=1.0)
            )
        return candidates

    def _call_vllm(
        self,
        prompt: str,
        temperature: float,
        max_tokens: int,
        system_prompt: str | None = None,
    ) -> str:
        base = self.config.base_url.rstrip("/")
        url = f"{base}/chat/completions" if base.endswith("/v1") else f"{base}/v1/chat/completions"

        payload = {
            "model": self.config.model,
            "messages": self._build_messages(prompt, system_prompt),
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        response = httpx.post(
            url,
            json=payload,
            headers=self._build_vllm_headers(),
            timeout=self.config.timeout_seconds,
        )
        response.raise_for_status()
        data = response.json()
        return str(data["choices"][0]["message"]["content"])

    def _call_huggingface(
        self,
        prompt: str,
        temperature: float,
        max_tokens: int,
        system_prompt: str | None = None,
    ) -> str:
        if self._hf_model is None or self._hf_tokenizer is None:
            from transformers import AutoModelForCausalLM, AutoTokenizer

            self._hf_tokenizer = AutoTokenizer.from_pretrained(self.config.model)
            self._hf_model = AutoModelForCausalLM.from_pretrained(
                self.config.model,
                device_map="auto",
            )

        full_prompt = f"{system_prompt}\n\n{prompt}" if system_prompt else prompt
        inputs = self._hf_tokenizer(full_prompt, return_tensors="pt")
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
