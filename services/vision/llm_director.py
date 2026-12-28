import json
import os
from typing import Any


SYSTEM_INSTRUCTION = """
You are an Expert Pedagogical Art Director and Nepali Cultural Specialist. 
Read the provided Nepali textbook text and extract distinct visual concepts. 

### INSTRUCTIONS:
1. READ the text and target grade level.
2. DECIDE if illustrations are necessary.
3. CLASSIFY each required image as either "CONCEPTUAL" or "FACTUAL".
   - "CONCEPTUAL": Abstract ideas, stories, daily life, landscapes, general textbook illustrations.
   - "FACTUAL": Use this if a strict scientific diagram, official map, or anatomical chart is required to understanding the text.
4. GENERATE the `english_query` for each:
   - If CONCEPTUAL: Write a descriptive, concised English prompt. YOU MUST INJECT NEPALI CULTURE.
   - If FACTUAL: Write a VERY SHORT, keyword-only search query. NO full sentences. (e.g., "Nepal administrative map", "Photosynthesis diagram").
"""


class LLMArtDirector:
    def __init__(self, api_key: str | None = None, model: str | None = None):
        self.api_key = (
            api_key if api_key is not None else os.getenv("GEMINI_API_KEY")
        )
        self.model = model or os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
        self._client = None

    def _get_client(self):
        if not self.api_key:
            raise RuntimeError(
                "Vision planning is not configured. Set GEMINI_API_KEY in .env."
            )
        if self._client is None:
            try:
                from google import genai
                from google.genai import types
            except ImportError as exc:
                raise RuntimeError(
                    "Install google-genai to enable vision planning."
                ) from exc
            self._client = genai.Client(
                api_key=self.api_key,
                http_options=types.HttpOptions(timeout=60_000),
            )
        return self._client

    def plan_images(
        self,
        prompt_ready_text: str,
        target_grade: str = "Grade 5",
        require_image: bool = False,
    ) -> dict:
        client = self._get_client()
        from google.genai import types

        system_instruction = SYSTEM_INSTRUCTION
        if require_image:
            system_instruction += (
                "\n\nThis text was explicitly selected by the user. You MUST return "
                "at least one relevant image prompt, even if you otherwise judge "
                "that illustrations are unnecessary. Set images_needed to true."
            )
        selection_instruction = (
            "\n\nThe user explicitly selected this passage. Return at least one "
            "relevant image prompt for it."
            if require_image
            else ""
        )
        response = client.models.generate_content(
            model=self.model,
            contents=(
                f"Target grade: {target_grade}\n\nNepali text:\n"
                f"{prompt_ready_text}{selection_instruction}"
            ),
            config=types.GenerateContentConfig(
                system_instruction=system_instruction,
                response_mime_type="application/json",
                response_schema={
                    "type": "OBJECT",
                    "properties": {
                        "images_needed": {"type": "BOOLEAN"},
                        "overall_reasoning": {"type": "STRING"},
                        "image_prompts": {
                            "type": "ARRAY",
                            "items": {
                                "type": "OBJECT",
                                "properties": {
                                    "image_type": {
                                        "type": "STRING",
                                        "enum": ["CONCEPTUAL", "FACTUAL"],
                                    },
                                    "english_query": {"type": "STRING"},
                                    "negative_prompt": {"type": "STRING"},
                                },
                                "required": ["image_type", "english_query"],
                            },
                        },
                    },
                    "required": [
                        "images_needed",
                        "overall_reasoning",
                        "image_prompts",
                    ],
                },
                temperature=0.4,
            ),
        )
        try:
            result: Any = json.loads(response.text or "")
        except (TypeError, json.JSONDecodeError) as exc:
            raise RuntimeError("The vision planner returned invalid JSON.") from exc
        if (
            not isinstance(result, dict)
            or not isinstance(result.get("image_prompts"), list)
        ):
            raise RuntimeError("The vision planner returned an invalid response shape.")
        prompts = []
        for item in result["image_prompts"]:
            if not isinstance(item, dict):
                continue
            image_type = str(item.get("image_type", "")).upper()
            query = str(item.get("english_query", "")).strip()
            if image_type not in {"CONCEPTUAL", "FACTUAL"} or not query:
                continue
            prompts.append(
                {
                    "image_type": image_type,
                    "english_query": query,
                    "negative_prompt": (
                        str(item.get("negative_prompt", ""))
                        if image_type == "CONCEPTUAL"
                        else ""
                    ),
                }
            )
        used_fallback = require_image and not prompts
        if used_fallback:
            excerpt = " ".join(prompt_ready_text.split())[:320]
            prompts.append(
                {
                    "image_type": "CONCEPTUAL",
                    "english_query": (
                        "Create a culturally respectful Nepali textbook illustration "
                        f"that clearly depicts this selected passage: {excerpt}"
                    ),
                    "negative_prompt": "",
                }
            )
        return {
            "images_needed": bool(prompts)
            if require_image
            else bool(result.get("images_needed") and prompts),
            "overall_reasoning": (
                "A fallback visual prompt was created because the planner returned "
                "no valid image prompts for the selected text."
                if used_fallback
                else str(result.get("overall_reasoning", ""))
            ),
            "image_prompts": prompts,
        }
