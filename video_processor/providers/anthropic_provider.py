"""Anthropic provider implementation."""

import base64
import logging
import os
from pathlib import Path
from typing import Optional

import anthropic
from dotenv import load_dotenv

from video_processor.providers.base import BaseProvider, ModelInfo, ProviderRegistry

load_dotenv()
logger = logging.getLogger(__name__)

# Model tiers, low to high. A tier name stands for the newest model in it.
TIERS = ("haiku", "sonnet", "opus")


class AnthropicProvider(BaseProvider):
    """Anthropic Claude API provider."""

    provider_name = "anthropic"

    def __init__(self, api_key: Optional[str] = None):
        self.api_key = api_key or os.getenv("ANTHROPIC_API_KEY")
        if not self.api_key:
            raise ValueError("ANTHROPIC_API_KEY not set")
        self.client = anthropic.Anthropic(api_key=self.api_key)
        self._tier_models: dict[str, str] = {}

    def _resolve_model(self, model: Optional[str]) -> str:
        """Turn a tier name (or no model) into the newest model in that tier.

        No model id is hardcoded, so a model retirement needs no code change.
        An explicit model id is returned as given.
        """
        tier = model or "haiku"
        if tier not in TIERS:
            return tier
        if tier not in self._tier_models:
            prefix = f"claude-{tier}-"
            candidates = [m for m in self.client.models.list(limit=1000) if m.id.startswith(prefix)]
            if not candidates:
                raise RuntimeError(f"Anthropic lists no {tier} model")
            self._tier_models[tier] = max(candidates, key=lambda m: m.created_at).id
        return self._tier_models[tier]

    @staticmethod
    def _text(response) -> str:
        """Text of a response; current models can return thinking blocks first."""
        return "".join(b.text for b in response.content if b.type == "text")

    def chat(
        self,
        messages: list[dict],
        max_tokens: int = 4096,
        temperature: float = 0.7,
        model: Optional[str] = None,
    ) -> str:
        model = self._resolve_model(model)

        # Anthropic requires system messages as a top-level parameter
        system_parts = []
        chat_messages = []
        for msg in messages:
            if msg.get("role") == "system":
                system_parts.append(msg["content"])
            else:
                chat_messages.append(msg)

        kwargs = {
            "model": model,
            "messages": chat_messages,
            "max_tokens": max_tokens,
        }  # temperature is not sent: current Claude models reject non-default values
        if system_parts:
            kwargs["system"] = "\n\n".join(system_parts)

        response = self.client.messages.create(**kwargs)
        self._last_usage = {
            "input_tokens": getattr(response.usage, "input_tokens", 0),
            "output_tokens": getattr(response.usage, "output_tokens", 0),
        }
        return self._text(response)

    def analyze_image(
        self,
        image_bytes: bytes,
        prompt: str,
        max_tokens: int = 4096,
        model: Optional[str] = None,
    ) -> str:
        model = self._resolve_model(model)
        b64 = base64.b64encode(image_bytes).decode()
        response = self.client.messages.create(
            model=model,
            messages=[
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image",
                            "source": {
                                "type": "base64",
                                "media_type": "image/jpeg",
                                "data": b64,
                            },
                        },
                        {"type": "text", "text": prompt},
                    ],
                }
            ],
            max_tokens=max_tokens,
        )
        self._last_usage = {
            "input_tokens": getattr(response.usage, "input_tokens", 0),
            "output_tokens": getattr(response.usage, "output_tokens", 0),
        }
        return self._text(response)

    def transcribe_audio(
        self,
        audio_path: str | Path,
        language: Optional[str] = None,
        model: Optional[str] = None,
    ) -> dict:
        raise NotImplementedError(
            "Anthropic does not provide a dedicated transcription API. "
            "Use OpenAI Whisper or Gemini for transcription."
        )

    def list_models(self) -> list[ModelInfo]:
        models = []
        try:
            page = self.client.models.list(limit=100)
            for m in page.data:
                mid = m.id
                caps = ["chat", "vision"]  # All Claude models support chat + vision
                models.append(
                    ModelInfo(
                        id=mid,
                        provider="anthropic",
                        display_name=getattr(m, "display_name", mid),
                        capabilities=caps,
                    )
                )
        except Exception as e:
            logger.warning(f"Failed to list Anthropic models: {e}")
        return sorted(models, key=lambda m: m.id)


ProviderRegistry.register(
    name="anthropic",
    provider_class=AnthropicProvider,
    env_var="ANTHROPIC_API_KEY",
    model_prefixes=["claude-", *TIERS],
    default_models={
        "chat": "haiku",
        "vision": "haiku",
        "audio": "",
    },
)
