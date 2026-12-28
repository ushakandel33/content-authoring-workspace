import unittest

from services.assistant_service import AssistantService


class AssistantServiceTests(unittest.TestCase):
    def test_custom_instruction_and_text_are_sent_to_the_model(self):
        class FakeModels:
            def generate_content(self, *, model, contents):
                self.model = model
                self.contents = contents
                return type("Response", (), {"text": "परिणाम"})()

        class FakeClient:
            def __init__(self):
                self.models = FakeModels()

        assistant = AssistantService("test-key", "test-model")
        assistant._client = FakeClient()

        result = assistant.run(
            "custom",
            "मूल पाठ",
            "पूरा सन्दर्भ",
            "यसलाई अझ रमाइलो बनाउनुहोस्।",
        )

        self.assertEqual(result, {"text": "परिणाम", "task": "custom"})
        self.assertEqual(assistant._client.models.model, "test-model")
        self.assertIn("यसलाई अझ रमाइलो बनाउनुहोस्।", assistant._client.models.contents)
        self.assertIn("मूल पाठ", assistant._client.models.contents)
        self.assertIn("पूरा सन्दर्भ", assistant._client.models.contents)

    def test_custom_task_requires_an_instruction(self):
        assistant = AssistantService("test-key", "test-model")

        with self.assertRaisesRegex(ValueError, "custom instruction"):
            assistant.run("custom", "मूल पाठ")


if __name__ == "__main__":
    unittest.main()
