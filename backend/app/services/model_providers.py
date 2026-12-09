from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, Field

from app.core.config import get_settings


class ModelProviderError(Exception):
    """Raised when a provider call fails or is misconfigured."""


class ProviderNotConfiguredError(ModelProviderError):
    """Raised when required provider credentials are unavailable."""


class ProviderValidationError(ModelProviderError):
    """Raised when provider input configuration is invalid."""


class AgentProviderRequest(BaseModel):
    model: str
    system_prompt: str = ""
    user_prompt: str
    temperature: float = Field(ge=0.0, le=2.0)
    max_tokens: int = Field(ge=1, le=8192)
    timeout_seconds: int = Field(ge=1, le=300)
    input_payload: dict[str, Any] = Field(default_factory=dict)
    metadata: dict[str, Any] = Field(default_factory=dict)


class AgentProviderResponse(BaseModel):
    output_text: str
    model: str
    provider: str
    raw_output: dict[str, Any] = Field(default_factory=dict)
    token_usage: dict[str, int] = Field(default_factory=dict)


class ModelProvider(Protocol):
    name: str

    async def invoke(self, request: AgentProviderRequest) -> AgentProviderResponse: ...


@dataclass(slots=True)
class OpenAIProvider:
    name: str = "openai"

    async def invoke(self, request: AgentProviderRequest) -> AgentProviderResponse:
        settings = get_settings()
        if not settings.openai_api_key:
            raise ProviderNotConfiguredError(
                "OPENAI_API_KEY is not configured on the server"
            )

        messages = []
        if request.system_prompt:
            messages.append(SystemMessage(content=request.system_prompt))
        messages.append(HumanMessage(content=request.user_prompt))

        try:
            llm = ChatOpenAI(
                model=request.model,
                api_key=settings.openai_api_key,
                temperature=request.temperature,
                timeout=request.timeout_seconds,
                max_tokens=request.max_tokens,
            )
            response = await llm.ainvoke(messages)
        except Exception as exc:  # noqa: BLE001
            raise ModelProviderError(f"OpenAI provider error: {exc}") from exc

        token_usage = {}
        usage = getattr(response, "usage_metadata", None)
        if isinstance(usage, dict):
            for key in ("input_tokens", "output_tokens", "total_tokens"):
                value = usage.get(key)
                if isinstance(value, int):
                    token_usage[key] = value

        return AgentProviderResponse(
            output_text=str(response.content),
            model=request.model,
            provider=self.name,
            raw_output={"content": str(response.content)},
            token_usage=token_usage,
        )


def get_chat_model(request: AgentProviderRequest):
    """Chat model used by the tool-calling loop (patched in tests)."""
    settings = get_settings()
    if settings.llm_provider == "ollama":
        # Server-level choice (never per request): local Ollama through its
        # OpenAI-compatible endpoint, same as the ai_agent node.
        return ChatOpenAI(
            model=request.model,
            api_key=settings.ollama_api_key,
            base_url=settings.ollama_base_url,
            temperature=request.temperature,
            timeout=request.timeout_seconds,
            max_tokens=request.max_tokens,
        )
    if not settings.openai_api_key:
        raise ProviderNotConfiguredError("OPENAI_API_KEY is not configured on the server")
    return ChatOpenAI(
        model=request.model,
        api_key=settings.openai_api_key,
        temperature=request.temperature,
        timeout=request.timeout_seconds,
        max_tokens=request.max_tokens,
    )


def get_provider(provider_name: str) -> ModelProvider:
    if provider_name == "openai":
        return OpenAIProvider()
    raise ProviderValidationError(f"Unsupported model provider '{provider_name}'")
