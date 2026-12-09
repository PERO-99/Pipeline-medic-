"""Google Gemini HTTP client for bounded tool-calling inference."""

import json
import os
import re
import urllib.request
from typing import Any

DEFAULT_MODEL = "gemini-3.5-flash-lite"
DEFAULT_FALLBACK_MODEL = "gemini-flash-lite-latest"

SAFETY_SETTINGS: list[dict[str, str]] = [
    {"category": c, "threshold": "BLOCK_MEDIUM_AND_ABOVE"}
    for c in (
        "HARM_CATEGORY_HARASSMENT",
        "HARM_CATEGORY_HATE_SPEECH",
        "HARM_CATEGORY_SEXUALLY_EXPLICIT",
        "HARM_CATEGORY_DANGEROUS_CONTENT",
    )
]


def _validated_model(model_name: str) -> str:
    """Validate that a Gemini model identifier contains only safe characters."""
    if not re.fullmatch(r"[a-zA-Z0-9.-]+", model_name):
        raise ValueError("Invalid Gemini model identifier")
    return model_name


class GeminiToolClient:
    """Minimal REST client invoking Gemini function calling with server-side credentials."""

    def __init__(self, system_instruction: str, function_declarations: list[dict[str, Any]]) -> None:
        """Store system prompt and allowed function declarations."""
        self.system_instruction = system_instruction
        self.function_declarations = function_declarations

    def generate(self, model: str, contents: list[dict[str, Any]], timeout_s: float = 12.0) -> dict[str, Any]:
        """Execute one bounded Gemini generateContent call."""
        key = os.environ.get("GEMINI_API_KEY")
        if not key:
            raise RuntimeError("Gemini configuration unavailable")
        safe_model = _validated_model(model)
        payload = {
            "systemInstruction": {"parts": [{"text": self.system_instruction}]},
            "contents": contents,
            "tools": [{"functionDeclarations": self.function_declarations}],
            "toolConfig": {"functionCallingConfig": {"mode": "ANY"}},
            "safetySettings": SAFETY_SETTINGS,
            "generationConfig": {"temperature": 0.1, "maxOutputTokens": 512},
        }
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{safe_model}:generateContent"
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode(),
            headers={"x-goog-api-key": key, "Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            return dict(json.loads(resp.read(131072)))
