from typing import Any


TASK_INSTRUCTIONS = {
    "grammar": "Correct Nepali grammar and spelling while preserving meaning and tone.",
    "simplify": "Rewrite the Nepali text using simpler, age-appropriate vocabulary and sentences.",
    "expand": "Expand the Nepali text with relevant, accurate detail while preserving its intent.",
    "rewrite": "Rewrite the Nepali text for clarity and flow without changing its meaning.",
    "headings": "Suggest three concise, relevant Nepali headings for this text.",
    "custom": "Follow the user's custom instructions for the text.",
}


class AssistantService:
    def __init__(self, api_key: str | None, model: str):
        self.api_key = api_key
        self.model = model
        self._client = None

    def run(
        self, task: str, text: str, context: str = "", custom_instruction: str = ""
    ) -> dict[str, Any]:
        instruction = TASK_INSTRUCTIONS.get(task)
        if instruction is None:
            raise ValueError("Unsupported assistant task.")
        if task == "custom" and not custom_instruction.strip():
            raise ValueError("Provide a custom instruction.")
        if not text.strip():
            raise ValueError("Select or enter some text first.")
        if not self.api_key:
            raise RuntimeError(
                "AI writing assistance is not configured. Set GEMINI_API_KEY in .env."
            )
        if self._client is None:
            try:
                from google import genai
            except ImportError as exc:
                raise RuntimeError(
                    "Install the google-genai package to enable AI assistance."
                ) from exc
            self._client = genai.Client(api_key=self.api_key)
        prompt = f"{instruction}\n"
        if task == "custom":
            prompt += (
                "Return only the requested result, without prefatory commentary.\n"
                f"Custom instructions:\n{custom_instruction.strip()[:1000]}\n"
            )
        else:
            prompt += (
                "Respond in Nepali. Return only the revised text or heading suggestions, "
                "without prefatory commentary.\n"
            )
        prompt += f"Context:\n{context[:4000]}\n\nText:\n{text[:12000]}"
        response = self._client.models.generate_content(
            model=self.model, contents=prompt
        )
        output = (response.text or "").strip()
        if not output:
            raise RuntimeError("The AI provider returned an empty response.")
        return {"text": output, "task": task}
