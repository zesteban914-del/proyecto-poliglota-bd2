"""Cliente de Google Gemini. La clave se toma SOLO de la variable de entorno GEMINI_API_KEY."""
from __future__ import annotations

import json
import re
import time

from ..config import Settings


class LLMUnavailable(RuntimeError):
    pass


class GeminiClient:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._client = None
        self._legacy = None

    @property
    def available(self) -> bool:
        return self.settings.has_gemini

    @property
    def model(self) -> str:
        return self.settings.gemini_model

    def _ensure(self) -> None:
        if not self.available:
            raise LLMUnavailable("GEMINI_API_KEY no está configurada en el archivo .env")
        if self._client is not None or self._legacy is not None:
            return
        try:
            from google import genai  # SDK actual: google-genai

            self._client = genai.Client(api_key=self.settings.gemini_api_key)
        except ImportError:
            try:
                import google.generativeai as legacy  # SDK anterior

                legacy.configure(api_key=self.settings.gemini_api_key)
                self._legacy = legacy.GenerativeModel(self.model)
            except ImportError as exc:
                raise LLMUnavailable("Instale el paquete google-genai (pip install google-genai)") from exc

    def generate(self, prompt: str, temperature: float = 0.1, retries: int = 2) -> str:
        self._ensure()
        last_exc: Exception | None = None
        for attempt in range(retries + 1):
            try:
                if self._client is not None:
                    from google.genai import types

                    resp = self._client.models.generate_content(
                        model=self.model, contents=prompt,
                        config=types.GenerateContentConfig(temperature=temperature))
                else:
                    resp = self._legacy.generate_content(prompt, generation_config={"temperature": temperature})
                text = getattr(resp, "text", None) or ""
                if text.strip():
                    return text
                raise RuntimeError("Gemini devolvió una respuesta vacía")
            except Exception as exc:  # noqa: BLE001 - red, cuota, bloqueo de seguridad...
                last_exc = exc
                time.sleep(1.5 * (attempt + 1))
        raise LLMUnavailable(f"Gemini no respondió: {last_exc}")


def extract_code_block(text: str, lang: str = "sql") -> str:
    m = re.search(r"```(?:%s)?[ \t]*\r?\n(.*?)```" % lang, text, re.S | re.I)
    if m:
        return m.group(1).strip()
    m = re.search(r"```[a-zA-Z]*[ \t]*\r?\n(.*?)```", text, re.S)
    return (m.group(1) if m else text).strip()


def extract_json(text: str):
    raw = extract_code_block(text, "json")
    m = re.search(r"[\[{].*[\]}]", raw, re.S)
    return json.loads(m.group(0) if m else raw)
