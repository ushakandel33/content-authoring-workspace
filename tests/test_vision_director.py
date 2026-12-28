import json
import sys
import unittest
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

from services.vision.llm_director import LLMArtDirector


class VisionDirectorTests(unittest.TestCase):
    def run_director(self, response_data, require_image):
        class FakeModels:
            request = None

            @classmethod
            def generate_content(cls, **kwargs):
                cls.request = kwargs
                return SimpleNamespace(text=json.dumps(response_data))

        fake_genai = ModuleType("google.genai")
        fake_genai.types = SimpleNamespace(
            GenerateContentConfig=lambda **kwargs: kwargs
        )
        fake_google = ModuleType("google")
        fake_google.__path__ = []
        fake_google.genai = fake_genai
        client = SimpleNamespace(models=FakeModels)
        director = LLMArtDirector(api_key="test-key")

        with (
            patch.dict(
                sys.modules,
                {"google": fake_google, "google.genai": fake_genai},
            ),
            patch.object(director, "_get_client", return_value=client),
        ):
            result = director.plan_images(
                "बिरुवाको कोषमा विभिन्न भाग हुन्छन्।",
                require_image=require_image,
            )
        return result, FakeModels.request

    def test_selected_text_always_gets_a_prompt_when_model_returns_none(self):
        result, request = self.run_director(
            {
                "images_needed": False,
                "overall_reasoning": "No image is necessary.",
                "image_prompts": [],
            },
            require_image=True,
        )

        self.assertTrue(result["images_needed"])
        self.assertEqual(len(result["image_prompts"]), 1)
        self.assertEqual(result["image_prompts"][0]["image_type"], "CONCEPTUAL")
        self.assertTrue(result["image_prompts"][0]["english_query"])
        self.assertIn("fallback visual prompt", result["overall_reasoning"])
        self.assertIn("MUST return", request["config"]["system_instruction"])

    def test_automatic_text_can_still_return_no_prompts(self):
        result, _request = self.run_director(
            {
                "images_needed": False,
                "overall_reasoning": "No image is necessary.",
                "image_prompts": [],
            },
            require_image=False,
        )

        self.assertFalse(result["images_needed"])
        self.assertEqual(result["image_prompts"], [])


if __name__ == "__main__":
    unittest.main()
