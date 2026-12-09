import json
import os
import re
import urllib.request

DEFAULT_MODEL = "gemini-3.5-flash-lite"
DEFAULT_FALLBACK_MODEL = "gemini-flash-lite-latest"

SAFETY_SETTINGS = [
    {"category": c, "threshold": "BLOCK_MEDIUM_AND_ABOVE"}
    for c in (
        "HARM_CATEGORY_HARASSMENT",
        "HARM_CATEGORY_HATE_SPEECH",
        "HARM_CATEGORY_SEXUALLY_EXPLICIT",
        "HARM_CATEGORY_DANGEROUS_CONTENT",
    )
]


def _validated_model(model_name):
    if not re.fullmatch(r"[a-zA-Z0-9.-]+", model_name):
        raise ValueError("Invalid Gemini model identifier")
    return model_name


class GeminiToolClient:
    def __init__(self, system_instruction, function_declarations):
        self.system_instruction = system_instruction
        self.function_declarations = function_declarations

    def generate(self, model, contents, timeout_s=12.0):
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
            return json.loads(resp.read(131072))


def repair_advisor(evidence):
    key = os.environ.get("GEMINI_API_KEY")
    model = _validated_model(os.environ.get("GEMINI_MODEL", DEFAULT_MODEL))
    if not key:
        raise RuntimeError("Gemini configuration unavailable")
    options = ["trim", "dedupe", "combined", "inspect"]
    instruction = (
        "Select an initial candidate to normalize whitespace in identifiers or remove exact duplicate rows. "
        "An independent verifier will check your choice."
    )
    payload = {
        "systemInstruction": {"parts": [{"text": instruction}]},
        "contents": [{"parts": [{"text": json.dumps(evidence)}]}],
        "safetySettings": SAFETY_SETTINGS,
        "generationConfig": {
            "maxOutputTokens": 256,
            "responseMimeType": "text/x.enum",
            "responseSchema": {"type": "STRING", "enum": options},
        },
    }
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        headers={"x-goog-api-key": key, "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=12) as response:
        body = json.loads(response.read(65536))
    return body["candidates"][0]["content"]["parts"][0]["text"].strip(), body.get("usageMetadata", {})
