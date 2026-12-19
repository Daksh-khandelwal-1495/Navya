"""OpenAI-compatible chat models, such as NVIDIA's free Nemotron endpoints."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

from navya.planner import PlanningError
from navya.planners.model import Post, ToolInfo, _prompt, parse_model_plan

NVIDIA_URL = "https://integrate.api.nvidia.com/v1"
NVIDIA_DEFAULT_MODEL = "nvidia/nemotron-3-ultra-550b-a55b"
NVIDIA_FAST_MODEL = "nvidia/nemotron-3.5-lightning-30b-a3b"
NVIDIA_VISION_MODEL = "nvidia/nemotron-3.5-super-vl-120b-a12b"
_THINK = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_FENCE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL)


def extract_json(text: str) -> str:
    """Drop reasoning blocks and chatter around the JSON object a model returned."""

    text = _THINK.sub("", text).strip()
    if fenced := _FENCE.match(text):
        text = fenced.group(1)
    start, end = text.find("{"), text.rfind("}")
    return text[start : end + 1] if 0 <= start < end else text


def _post(url: str, payload: dict[str, Any], headers: dict[str, str]) -> dict[str, Any]:
    import httpx

    response = httpx.post(url, json=payload, headers=headers, timeout=180.0)
    response.raise_for_status()
    data = response.json()
    if not isinstance(data, dict):
        raise PlanningError("Model endpoint returned an unexpected payload.")
    return data


class OpenAICompatibleModel:
    """Chat completions over HTTPS with a bearer key; usable as planner or agent model."""

    remote = True

    notice = (
        "CLOUD MODEL (NVIDIA): your task, the tool list and, for the agent, tool results such "
        "as file and page text are sent to NVIDIA. Screenshot images are never sent."
    )

    def __init__(
        self,
        model: str,
        api_key: str,
        base_url: str,
        post: Post | None = None,
        tools: list[ToolInfo] | None = None,
        max_steps: int = 8,
    ) -> None:
        if urlsplit(base_url).scheme != "https":
            raise PlanningError("The model endpoint must use HTTPS; the API key is sent with it.")
        self.model, self.base_url = model, base_url.rstrip("/")
        self._api_key = api_key
        self._post = post or _post
        self.tools, self.max_steps = tools or [], max_steps
        self.vision_model = NVIDIA_VISION_MODEL

    @classmethod
    def nvidia_from_env(
        cls,
        tools: list[ToolInfo] | None = None,
        env: Mapping[str, str] | None = None,
        share_results: bool = False,
        max_steps: int = 8,
    ) -> OpenAICompatibleModel:
        """Build from NAVYA_NVIDIA_* settings, only after the cloud opt-ins."""

        values = os.environ if env is None else env
        if values.get("NAVYA_CLOUD_ENABLED") != "1":
            raise PlanningError("Cloud models are off; set NAVYA_CLOUD_ENABLED=1 in .env to opt in.")
        key = values.get("NAVYA_NVIDIA_API_KEY", "").strip()
        if not key:
            raise PlanningError("No NVIDIA key: paste it after NAVYA_NVIDIA_API_KEY= in .env.")
        if share_results and values.get("NAVYA_CLOUD_SHARE_RESULTS") != "1":
            raise PlanningError(
                "The cloud agent sends tool results (file text, page text) to the model; "
                "set NAVYA_CLOUD_SHARE_RESULTS=1 to allow that."
            )
        built = cls(
            values.get("NAVYA_NVIDIA_MODEL") or NVIDIA_DEFAULT_MODEL,
            key,
            values.get("NAVYA_NVIDIA_URL") or NVIDIA_URL,
            tools=tools,
            max_steps=max_steps,
        )
        built.vision_model = values.get("NAVYA_NVIDIA_VISION_MODEL") or NVIDIA_VISION_MODEL
        return built

    def complete(self, system: str, user: str, schema: dict[str, Any] | None = None) -> str:
        """One chat completion, JSON mode when the model supports it."""

        import httpx

        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "temperature": 0,
            "max_tokens": 4096,
            "response_format": {"type": "json_object"},
        }
        headers = {"Authorization": f"Bearer {self._api_key}", "Accept": "application/json"}
        url = f"{self.base_url}/chat/completions"
        for attempt in range(2):
            try:
                reply = self._post(url, payload, headers)
                message = reply["choices"][0]["message"]
                return extract_json(str(message.get("content") or ""))
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                if attempt == 0 and status in {400, 422}:
                    payload.pop("response_format", None)  # some models reject JSON mode
                    continue
                hint = " (check the API key)" if status in {401, 403} else ""
                raise PlanningError(f"The NVIDIA model returned HTTP {status}{hint}.") from None
            except PlanningError:
                raise
            except Exception as exc:  # noqa: BLE001 - never echo headers or the key.
                raise PlanningError(
                    f"Could not get a reply from the NVIDIA model: {type(exc).__name__}"
                ) from None
        raise PlanningError("The NVIDIA model did not return a reply.")

    def describe_image(self, png: bytes, prompt: str, model: str | None = None) -> str:
        """Send one PNG image with a prompt to a vision model; returns its text."""

        import base64

        import httpx

        payload: dict[str, Any] = {
            "model": model or self.vision_model,
            "temperature": 0,
            "max_tokens": 2_000,
            "messages": [{"role": "user", "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url",
                 "image_url": {"url": "data:image/png;base64," + base64.b64encode(png).decode()}},
            ]}],
        }
        headers = {"Authorization": f"Bearer {self._api_key}", "Accept": "application/json"}
        try:
            reply = self._post(f"{self.base_url}/chat/completions", payload, headers)
            text = str(reply["choices"][0]["message"].get("content") or "")
        except httpx.HTTPStatusError as exc:
            raise PlanningError(
                f"The vision model returned HTTP {exc.response.status_code}."
            ) from None
        except Exception as exc:  # noqa: BLE001 - never echo headers or the key.
            raise PlanningError(f"Could not reach the vision model: {type(exc).__name__}") from None
        return _THINK.sub("", text).strip()

    def plan(self, goal: str) -> Any:
        """Plan once (for ``navya run --planner cloud``)."""

        if not goal.strip():
            raise ValueError("A task goal cannot be empty.")
        content = self.complete(_prompt(self.tools, self.max_steps), goal.strip())
        return parse_model_plan(goal.strip(), content, self.tools, self.max_steps)
