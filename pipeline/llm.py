
import os
import json
import time
import requests
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from google.genai import Client


GEMINI_MODELS = [
    "gemini-flash-lite-latest",
    "gemini-3-flash-preview",
    "gemini-flash-latest",
]

GROQ_MODELS = [
    "openai/gpt-oss-120b",
    "openai/gpt-oss-20b",
    "qwen/qwen3.8-27b",
]


class GeminiClient:

    def __init__(self, api_key: str = None, model: str = None, groq_api_key: str = None):
        self.api_key = (api_key or os.getenv("GEMINI_API_KEY") or "").strip()
        self.groq_api_key = (groq_api_key or os.getenv("GROQ_API_KEY") or "").strip()
        self.has_gemini = bool(self.api_key and self.api_key != "dummy_key")
        self.is_configured = self.has_gemini or bool(self.groq_api_key)
        self.client = Client(api_key=self.api_key) if self.has_gemini else None
        self.model_name = model or GEMINI_MODELS[0]
        self._last_call = 0
        self._min_delay = 2  # seconds between calls

    def _rate_limit(self):
        if not self.is_configured:
            return
        elapsed = time.time() - self._last_call
        if elapsed < self._min_delay:
            time.sleep(self._min_delay - elapsed)
        self._last_call = time.time()

    def generate(self, prompt: str) -> str:
        if not self.is_configured or not self.client:
            return ""
        self._rate_limit()
        models_to_try = [self.model_name] + [m for m in GEMINI_MODELS if m != self.model_name]
        for model in models_to_try:
            try:
                with ThreadPoolExecutor(max_workers=1) as executor:
                    future = executor.submit(
                        self.client.models.generate_content,
                        model=model,
                        contents=prompt
                    )
                    response = future.result(timeout=10.0)
                    return response.text
            except Exception as e:
                print(f"[Gemini] Error with model {model}: {e}")
                continue
        return ""

    def generate_json(
        self,
        prompt: str,
        retries: int = 1
    ) -> dict:
        """
        JSON generation with strict timeout and multi-model failover.
        """
        if not self.is_configured:
            return {}

        json_prompt = (
            prompt
            + "\n\nCRITICAL: Output ONLY valid JSON. "
            + "No markdown. No code blocks. No explanation. "
            + "Just the raw JSON object starting with { "
            + "and ending with }"
        )

        if self.has_gemini and self.client:
            models_to_try = [self.model_name] + [m for m in GEMINI_MODELS if m != self.model_name]
            start_t = time.time()

            for model in models_to_try:
                # Keep Gemini budget <= 10s so Groq failover still fits inside 15s stage timeout
                if time.time() - start_t > 10:
                    break

                for attempt in range(retries):
                    self._rate_limit()

                    try:
                        with ThreadPoolExecutor(max_workers=1) as executor:
                            future = executor.submit(
                                self.client.models.generate_content,
                                model=model,
                                contents=json_prompt
                            )
                            response = future.result(timeout=8.0)

                        raw = response.text.strip()

                        # Strip markdown code blocks if present
                        if raw.startswith("```"):
                            lines = raw.split('\n')
                            raw = '\n'.join(lines[1:-1])

                        if raw.startswith("json"):
                            raw = raw[4:].strip()

                        parsed = json.loads(raw)
                        if parsed:
                            return parsed

                    except FutureTimeoutError:
                        print(f"[Gemini] Timeout (8s) on {model} attempt {attempt + 1}")
                        break

                    except json.JSONDecodeError as e:
                        print(f"[Gemini] JSON parse failed on {model} attempt {attempt + 1}: {e}")

                    except Exception as e:
                        err_str = str(e).lower()
                        print(f"[Gemini] Error on {model} attempt {attempt + 1}: {e}")
                        if any(k in err_str for k in ["429", "quota", "resource_exhausted", "503", "404", "unavailable"]):
                            break

        if self.groq_api_key:
            groq_res = self._generate_json_groq(json_prompt)
            if groq_res:
                return groq_res

        print("[LLM] Gemini and Groq exhausted, returning empty dict for fallback script")
        return {}

    def _generate_json_groq(self, json_prompt: str) -> dict:
        """Fast failover to Groq OpenAI-compatible chat completions."""
        for model in GROQ_MODELS:
            try:
                res = requests.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    headers={
                        "Authorization": f"Bearer {self.groq_api_key}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": model,
                        "messages": [{"role": "user", "content": json_prompt}],
                        "response_format": {"type": "json_object"},
                        "temperature": 0.7,
                    },
                    timeout=8.0,
                )
                if res.status_code == 200:
                    content = res.json()["choices"][0]["message"]["content"].strip()
                    parsed = json.loads(content)
                    if parsed:
                        print(f"[Groq] Failover succeeded with {model}")
                        return parsed
                else:
                    print(f"[Groq] HTTP {res.status_code} on {model}: {res.text[:150]}")
            except Exception as e:
                print(f"[Groq] Error on {model}: {e}")
        return {}

    async def generate_json_async(self, prompt: str) -> dict:
        import asyncio
        return await asyncio.to_thread(self.generate_json, prompt)
