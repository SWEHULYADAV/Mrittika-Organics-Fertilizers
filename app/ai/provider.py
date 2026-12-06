from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol
from urllib.parse import urlparse

import httpx


@dataclass(frozen=True)
class ChatMessage:
    role: str
    content: str


@dataclass(frozen=True)
class RetrievedContext:
    facts: tuple[str, ...]
    sources: tuple[str, ...]


@dataclass(frozen=True)
class AISettings:
    max_output_chars: int = 2000
    timeout_seconds: float = 20.0


@dataclass(frozen=True)
class AIResponse:
    text: str
    sources: tuple[str, ...]


class AIProvider(Protocol):
    async def generate_response(
        self,
        *,
        messages: list[ChatMessage],
        context: RetrievedContext,
        settings: AISettings,
    ) -> AIResponse:
        """Generate a grounded response using an approved provider implementation."""
        raise NotImplementedError


class DisabledAIProvider:
    async def generate_response(
        self,
        *,
        messages: list[ChatMessage],
        context: RetrievedContext,
        settings: AISettings,
    ) -> AIResponse:
        return AIResponse(
            text="AI assistance is currently disabled. Please use phone or WhatsApp support.",
            sources=(),
        )


def resolve_ai_provider_config(
    api_key: str,
    *,
    base_url: str = "",
    model: str = "",
) -> tuple[str, str]:
    """Infer sensible base URL and model from an API key when omitted."""
    clean_key = api_key.strip()
    resolved_url = base_url.strip().rstrip("/")
    resolved_model = model.strip()
    if clean_key.startswith("gsk_"):
        return (
            resolved_url or "https://api.groq.com/openai/v1",
            resolved_model or "llama-3.3-70b-versatile",
        )
    if clean_key.startswith("sk-or-"):
        return (
            resolved_url or "https://openrouter.ai/api/v1",
            resolved_model or "openai/gpt-4o-mini",
        )
    if clean_key.startswith("AIza"):
        return (
            resolved_url or "https://generativelanguage.googleapis.com/v1beta/openai",
            resolved_model or "gemini-2.5-flash",
        )
    return (
        resolved_url or "https://api.openai.com/v1",
        resolved_model or "gpt-4o-mini",
    )


class OpenAICompatibleProvider:
    """Backend-only adapter for a configurable OpenAI-compatible chat endpoint."""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        parsed = urlparse(base_url)
        local_http = parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1"}
        if parsed.scheme != "https" and not local_http:
            raise ValueError("AI base URL must use HTTPS, except explicit localhost development")
        if not api_key.strip():
            raise ValueError("AI API key is required")
        if not model.strip():
            raise ValueError("AI model identifier is required")
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.transport = transport

    async def generate_response(
        self,
        *,
        messages: list[ChatMessage],
        context: RetrievedContext,
        settings: AISettings,
    ) -> AIResponse:
        facts = "\n".join(f"- {fact}" for fact in context.facts)
        system = (
            "You are the official website assistant for this organic soil-nutrition store. "
            "Answer ONLY questions about this website's products, crops, soil inputs, batch lab verification, "
            "ordering, COD/UPI checkout, shipping, wholesale applications, and published policies. "
            "Politely refuse unrelated off-topic queries and guide the visitor back to the store. "
            "Use only the approved facts below — never invent prices, stock, dosage, GST, or lab results.\n\n"
            f"Approved facts:\n{facts or '- No approved facts available.'}"
        )
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                *[{"role": m.role, "content": m.content[:4000]} for m in messages[-12:]],
            ],
            "temperature": 0.1,
        }
        async with httpx.AsyncClient(
            timeout=settings.timeout_seconds,
            transport=self.transport,
            follow_redirects=False,
        ) as client:
            response = await client.post(
                f"{self.base_url}/chat/completions",
                headers={"Authorization": f"Bearer {self.api_key}"},
                json=payload,
            )
            response.raise_for_status()
            data = response.json()
        try:
            text = str(data["choices"][0]["message"]["content"]).strip()
        except (KeyError, IndexError, TypeError) as exc:
            raise RuntimeError("AI provider returned an invalid response shape") from exc
        if not text:
            raise RuntimeError("AI provider returned an empty response")
        return AIResponse(text=text[: settings.max_output_chars], sources=context.sources)
