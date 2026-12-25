from __future__ import annotations

from abc import ABC, abstractmethod

from app.llm.schemas import LLMCallResult


class RateLimitError(RuntimeError):
    """Raised when the LLM provider returns HTTP 429 / RESOURCE_EXHAUSTED."""


class BaseEvaluator(ABC):
    """Abstract interface for Vision LLM evaluators.

    Implementations (Gemini, OpenAI-compatible, etc.) return a strict
    DealEvaluation wrapped in LLMCallResult along with token usage.
    """

    @abstractmethod
    async def evaluate(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        images: list[bytes],
        model: str,
    ) -> LLMCallResult:
        """Run a single multimodal evaluation call."""

    @abstractmethod
    async def close(self) -> None:
        """Release underlying HTTP clients or SDK resources."""
