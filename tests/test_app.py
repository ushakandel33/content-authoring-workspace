import json
import time
import unittest
from io import BytesIO
from pathlib import Path
from threading import Event
from tempfile import TemporaryDirectory
from unittest.mock import patch

from app import create_app
from services.documents import DocumentStore
from services.job_manager import JobManager
from services.nepali_scorer.scorer import ReadabilityScorer, classify_word_difficulty


class WorkspaceApiTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        root = Path(self.temporary.name)
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE_PATH": root / "test.sqlite3",
                "DATA_DIR": root / "data",
                "WORDLIST_PATH": Path(__file__).parents[1] / "data" / "words_by_grade.json",
                "UPLOAD_DIR": root / "uploads",
                "GENERATED_DIR": root / "generated",
                "CHROMA_DIR": root / "chroma",
                "EXTRACTED_IMAGES_DIR": root / "extracted",
                "GEMINI_API_KEY": None,
                "ENABLE_CHROMA": False,
                "JOB_WORKERS": 2,
            }
        )
        self.client = self.app.test_client()

    def tearDown(self):
        self.temporary.cleanup()

    def test_create_update_and_export_document(self):
        response = self.client.post("/api/documents", json={"title": "नेपाली पाठ"})
        self.assertEqual(response.status_code, 201)
        document = response.get_json()["document"]
        response = self.client.put(
            f"/api/documents/{document['id']}",
            json={
                "title": "पाठ",
                "content": "<h2>नमस्ते</h2><script>alert(1)</script><p>कक्षा चार</p>",
                "updated_at": document["updated_at"],
            },
        )
        self.assertEqual(response.status_code, 200)
        saved = response.get_json()["document"]
        self.assertNotIn("<script", saved["content"])
        self.assertIn("कक्षा चार", saved["plain_text"])
        export = self.client.get(f"/api/documents/{document['id']}/export?format=txt")
        self.assertEqual(export.status_code, 200)
        self.assertIn("कक्षा चार", export.get_data(as_text=True))

    def test_optimistic_update_reports_conflict(self):
        created = self.client.post("/api/documents", json={}).get_json()["document"]
        response = self.client.put(
            f"/api/documents/{created['id']}",
            json={"title": "Changed", "content": "<p>text</p>", "updated_at": "stale"},
        )
        self.assertEqual(response.status_code, 409)

    def test_readability_runs_as_background_job(self):
        response = self.client.post(
            "/api/readability/jobs",
            json={"text": "मेरो नाम सानु हो। म कक्षा दुईमा पढ्छु।"},
        )
        self.assertEqual(response.status_code, 202)
        job_id = response.get_json()["job"]["id"]
        deadline = time.time() + 10
        while time.time() < deadline:
            result = self.client.get(f"/api/readability/jobs/{job_id}").get_json()["job"]
            if result["status"] in {"complete", "failed"}:
                break
            time.sleep(0.02)
        self.assertEqual(result["status"], "complete", result.get("error"))
        self.assertGreater(result["result"]["total_words"], 0)
        self.assertEqual(
            set(result["result"]["classification_counts"]),
            {"Primary", "Intermediate", "Advanced"},
        )
        self.assertTrue(
            all(
                word["classification"] in {"Primary", "Intermediate", "Advanced"}
                for word in result["result"]["words"]
            )
        )

    def test_readability_rejects_invalid_parameters(self):
        response = self.client.post(
            "/api/readability/jobs",
            json={"text": "केही पाठ।", "parameters": {"threshold": 1000}},
        )
        self.assertEqual(response.status_code, 400)

    def test_readability_word_tiers_cover_score_boundaries_and_counts(self):
        self.assertEqual(classify_word_difficulty(33.32), "Primary")
        self.assertEqual(classify_word_difficulty(33.33), "Intermediate")
        self.assertEqual(classify_word_difficulty(66.66), "Intermediate")
        self.assertEqual(classify_word_difficulty(66.67), "Advanced")
        result = ReadabilityScorer({"कम": 1, "मध्यम": 6, "उच्च": 12}).score_text(
            "कम मध्यम उच्च कम",
            w1=1,
            w2=0,
            w3=0,
        )
        self.assertEqual(
            result["classification_counts"],
            {"Primary": 2, "Intermediate": 1, "Advanced": 1},
        )

    def test_readability_ignores_complete_english_words(self):
        result = ReadabilityScorer({"कम": 1, "पढ": 2}).score_text(
            "कम English पढ।",
        )
        self.assertEqual(result["total_words"], 2)
        self.assertEqual(result["english_word_count"], 1)
        self.assertEqual([word["word"] for word in result["words"]], ["कम", "पढ"])

    def test_missing_ai_key_is_reported_by_job(self):
        response = self.client.post(
            "/api/assistant/jobs",
            json={"task": "grammar", "text": "यो एउटा वाक्य हो।"},
        )
        self.assertEqual(response.status_code, 202)
        job_id = response.get_json()["job"]["id"]
        deadline = time.time() + 5
        while time.time() < deadline:
            job = self.client.get(f"/api/assistant/jobs/{job_id}").get_json()["job"]
            if job["status"] in {"complete", "failed"}:
                break
            time.sleep(0.02)
        self.assertEqual(job["status"], "failed")
        self.assertIn("GEMINI_API_KEY", job["error"])

    def test_custom_assistant_instruction_is_required_and_bounded(self):
        response = self.client.post(
            "/api/assistant/jobs",
            json={"task": "custom", "text": "यो एउटा वाक्य हो।"},
        )
        self.assertEqual(response.status_code, 400)

        response = self.client.post(
            "/api/assistant/jobs",
            json={
                "task": "custom",
                "text": "यो एउटा वाक्य हो।",
                "custom_instruction": "x" * 1001,
            },
        )
        self.assertEqual(response.status_code, 413)

        class FakeAssistant:
            @staticmethod
            def run(task, text, context, custom_instruction):
                return {"task": task, "text": custom_instruction}

        self.app.extensions["assistant"] = FakeAssistant()
        instruction = "Make this more engaging."
        response = self.client.post(
            "/api/assistant/jobs",
            json={
                "task": "custom",
                "text": "Some source text.",
                "custom_instruction": instruction,
            },
        )
        self.assertEqual(response.status_code, 202)
        job_id = response.get_json()["job"]["id"]
        deadline = time.time() + 5
        while time.time() < deadline:
            job = self.client.get(f"/api/assistant/jobs/{job_id}").get_json()["job"]
            if job["status"] in {"complete", "failed"}:
                break
            time.sleep(0.02)
        self.assertEqual(job["status"], "complete", job.get("error"))
        self.assertEqual(job["result"]["text"], instruction)

    def test_homepage_editor_and_health_routes(self):
        page = self.client.get("/")
        self.assertEqual(page.status_code, 200)
        self.assertIn("Your documents", page.get_data(as_text=True))
        self.assertIn("Create new document", page.get_data(as_text=True))
        self.assertNotIn("readability-categories", page.get_data(as_text=True))

        created = self.client.post("/editor/new", follow_redirects=True)
        self.assertEqual(created.status_code, 200)
        self.assertIn("readability-categories", created.get_data(as_text=True))
        document = self.app.extensions["documents"].list_documents()[0]
        self.assertIn(f'data-document-id="{document["id"]}"', created.get_data(as_text=True))
        self.assertIn("analyze-selection", created.get_data(as_text=True))

        opened = self.client.get(f'/editor/{document["id"]}')
        self.assertEqual(opened.status_code, 200)
        self.assertEqual(self.client.get("/editor/missing-document").status_code, 404)
        self.assertNotIn("Difficult words are underlined", created.get_data(as_text=True))
        homepage = self.client.get("/").get_data(as_text=True)
        self.assertIn(document["id"], homepage)
        self.assertIn(f"/editor/{document['id']}?print=1", homepage)
        self.assertIn("Save as PDF", homepage)
        self.assertNotIn(f"/api/documents/{document['id']}/export?format=html", homepage)
        self.assertEqual(self.client.get("/health").get_json()["status"], "ok")
        response = self.client.get("/static/js/editor.bundle.js")
        self.assertEqual(response.status_code, 200)
        response.close()

    def test_document_can_be_deleted(self):
        created = self.client.post("/api/documents", json={}).get_json()["document"]
        response = self.client.delete(f"/api/documents/{created['id']}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            self.client.get(f"/api/documents/{created['id']}").status_code, 404
        )

    def test_image_upload_validates_content_and_returns_local_url(self):
        from PIL import Image

        image_bytes = BytesIO()
        Image.new("RGB", (4, 4), "green").save(image_bytes, format="PNG")
        image_bytes.seek(0)
        response = self.client.post(
            "/api/uploads",
            data={"image": (image_bytes, "../नमूना.png")},
            content_type="multipart/form-data",
        )
        self.assertEqual(response.status_code, 201)
        url = response.get_json()["url"]
        self.assertTrue(url.startswith("/media/uploads/"))
        uploaded = self.client.get(url)
        self.assertEqual(uploaded.status_code, 200)
        uploaded.close()

    def test_vision_without_key_fails_as_a_visible_job(self):
        response = self.client.post(
            "/api/vision/jobs",
            json={"text": "बिरुवाले सूर्यको प्रकाश प्रयोग गर्छन्।"},
        )
        self.assertEqual(response.status_code, 202)
        job_id = response.get_json()["job"]["id"]
        deadline = time.time() + 5
        while time.time() < deadline:
            job = self.client.get(f"/api/vision/jobs/{job_id}").get_json()["job"]
            if job["status"] in {"complete", "failed"}:
                break
            time.sleep(0.02)
        self.assertEqual(job["status"], "failed")
        self.assertIn("GEMINI_API_KEY", job["error"])

    def test_vision_pipeline_completes_with_injected_services(self):
        class FakeDirector:
            def __init__(self, *_args):
                pass

            def plan_images(self, _text, _grade):
                return {
                    "images_needed": True,
                    "overall_reasoning": "A diagram helps.",
                    "image_prompts": [
                        {"image_type": "FACTUAL", "english_query": "plant cell diagram"}
                    ],
                }

        class FakeSearch:
            @staticmethod
            def acquire(query):
                return {
                    "images": [{"url": "/media/extracted/plant.png", "title": query}],
                    "warnings": [],
                }

        self.app.extensions["factual_search"] = FakeSearch()
        with patch("routes.vision_routes.LLMArtDirector", FakeDirector):
            response = self.client.post(
                "/api/vision/jobs",
                json={"text": "# बिरुवा\nबिरुवाको कोषमा विभिन्न भाग हुन्छन्।"},
            )
            self.assertEqual(response.status_code, 202)
            job_id = response.get_json()["job"]["id"]
            deadline = time.time() + 5
            while time.time() < deadline:
                job = self.client.get(f"/api/vision/jobs/{job_id}").get_json()["job"]
                if job["status"] in {"complete", "failed"}:
                    break
                time.sleep(0.02)
        self.assertEqual(job["status"], "complete", job.get("error"))
        self.assertEqual(job["result"]["suggestions"][0]["images"][0]["title"], "plant cell diagram")

    def test_vision_suggestions_persist_on_the_requested_document(self):
        class FakeDirector:
            def __init__(self, *_args):
                pass

            def plan_images(self, _text, _grade):
                return {
                    "images_needed": True,
                    "overall_reasoning": "A diagram helps.",
                    "image_prompts": [
                        {"image_type": "FACTUAL", "english_query": "plant cell diagram"}
                    ],
                }

        class FakeSearch:
            @staticmethod
            def acquire(query):
                return {
                    "images": [{"url": "/media/extracted/plant.png", "title": query}],
                    "warnings": [],
                }

        first = self.client.post("/api/documents", json={"title": "First"}).get_json()["document"]
        second = self.client.post("/api/documents", json={"title": "Second"}).get_json()["document"]
        self.app.extensions["factual_search"] = FakeSearch()
        with patch("routes.vision_routes.LLMArtDirector", FakeDirector):
            response = self.client.post(
                "/api/vision/jobs",
                json={
                    "text": "बिरुवाको कोषमा विभिन्न भाग हुन्छन्।",
                    "document_id": first["id"],
                },
            )
            self.assertEqual(response.status_code, 202)
            job_id = response.get_json()["job"]["id"]
            deadline = time.time() + 5
            while time.time() < deadline:
                job = self.client.get(f"/api/vision/jobs/{job_id}").get_json()["job"]
                if job["status"] in {"complete", "failed"}:
                    break
                time.sleep(0.02)

        self.assertEqual(job["status"], "complete", job.get("error"))
        first_saved = self.client.get(f"/api/documents/{first['id']}").get_json()["document"]
        second_saved = self.client.get(f"/api/documents/{second['id']}").get_json()["document"]
        self.assertEqual(first_saved["vision_suggestions"], job["result"])
        self.assertIsNone(second_saved["vision_suggestions"])

        missing_document = self.client.post(
            "/api/vision/jobs",
            json={"text": "Some text.", "document_id": "missing"},
        )
        self.assertEqual(missing_document.status_code, 404)

    def test_selection_vision_suggestions_are_separate_and_removable(self):
        require_image_calls = []

        class FakeDirector:
            def __init__(self, *_args):
                pass

            def plan_images(self, _text, _grade, require_image=False):
                require_image_calls.append(require_image)
                return {
                    "images_needed": True,
                    "overall_reasoning": "A diagram helps.",
                    "image_prompts": [
                        {"image_type": "FACTUAL", "english_query": "plant cell diagram"}
                    ],
                }

        class FakeSearch:
            @staticmethod
            def acquire(query):
                return {
                    "images": [{"url": "/media/extracted/plant.png", "title": query}],
                    "warnings": [],
                }

        document = self.client.post("/api/documents", json={}).get_json()["document"]
        self.app.extensions["factual_search"] = FakeSearch()
        with patch("routes.vision_routes.LLMArtDirector", FakeDirector):
            selection_response = self.client.post(
                "/api/vision/jobs",
                json={
                    "text": "The plant cell contains several parts.",
                    "document_id": document["id"],
                    "selection_id": "selection-1",
                },
            )
            self.assertEqual(selection_response.status_code, 202)
            selection_job_id = selection_response.get_json()["job"]["id"]
            deadline = time.time() + 5
            while time.time() < deadline:
                selection_job = self.client.get(
                    f"/api/vision/jobs/{selection_job_id}"
                ).get_json()["job"]
                if selection_job["status"] in {"complete", "failed"}:
                    break
                time.sleep(0.02)
            self.assertEqual(selection_job["status"], "complete")
            self.assertTrue(require_image_calls[-1])
            self.assertIsInstance(selection_job["result"]["retrieved_at"], (int, float))
            self.assertIsInstance(
                selection_job["result"]["suggestions"][0]["retrieved_at"],
                (int, float),
            )

            automatic_response = self.client.post(
                "/api/vision/jobs",
                json={
                    "text": "The whole document discusses plant cells.",
                    "document_id": document["id"],
                },
            )
            self.assertEqual(automatic_response.status_code, 202)
            automatic_job_id = automatic_response.get_json()["job"]["id"]
            deadline = time.time() + 5
            while time.time() < deadline:
                automatic_job = self.client.get(
                    f"/api/vision/jobs/{automatic_job_id}"
                ).get_json()["job"]
                if automatic_job["status"] in {"complete", "failed"}:
                    break
                time.sleep(0.02)
            self.assertEqual(automatic_job["status"], "complete")
            self.assertFalse(require_image_calls[-1])
            self.assertIsInstance(automatic_job["result"]["retrieved_at"], (int, float))

        saved = self.client.get(
            f"/api/documents/{document['id']}"
        ).get_json()["document"]
        self.assertEqual(saved["vision_suggestions"], automatic_job["result"])
        self.assertEqual(len(saved["vision_selection_suggestions"]), 1)
        self.assertEqual(
            saved["vision_selection_suggestions"][0]["result"],
            selection_job["result"],
        )

        removed = self.client.delete(
            f"/api/documents/{document['id']}/vision-selection-suggestions/selection-1"
        )
        self.assertEqual(removed.status_code, 200)
        saved = self.client.get(
            f"/api/documents/{document['id']}"
        ).get_json()["document"]
        self.assertEqual(saved["vision_selection_suggestions"], [])
        self.assertEqual(saved["vision_suggestions"], automatic_job["result"])

    def test_vision_result_preserves_factual_prompt_without_matching_images(self):
        class FakeDirector:
            def __init__(self, *_args):
                pass

            def plan_images(self, _text, _grade):
                return {
                    "images_needed": True,
                    "overall_reasoning": "A diagram helps.",
                    "image_prompts": [
                        {"image_type": "FACTUAL", "english_query": "plant cell diagram"}
                    ],
                }

        class EmptySearch:
            @staticmethod
            def acquire(_query):
                return {"images": [], "warnings": []}

        self.app.extensions["factual_search"] = EmptySearch()
        with patch("routes.vision_routes.LLMArtDirector", FakeDirector):
            response = self.client.post(
                "/api/vision/jobs",
                json={"text": "# बिरुवा\nबिरुवाको कोषमा विभिन्न भाग हुन्छन्।"},
            )
            job_id = response.get_json()["job"]["id"]
            deadline = time.time() + 5
            while time.time() < deadline:
                job = self.client.get(f"/api/vision/jobs/{job_id}").get_json()["job"]
                if job["status"] in {"complete", "failed"}:
                    break
                time.sleep(0.02)
        self.assertEqual(job["status"], "complete", job.get("error"))
        suggestion = job["result"]["suggestions"][0]
        self.assertEqual(suggestion["prompt"]["english_query"], "plant cell diagram")
        self.assertEqual(suggestion["images"], [])

    def test_vision_retries_after_cached_image_generation_failure(self):
        class FakeDirector:
            def __init__(self, *_args):
                pass

            def plan_images(self, _text, _grade):
                return {
                    "images_needed": True,
                    "overall_reasoning": "A conceptual illustration helps.",
                    "image_prompts": [
                        {
                            "image_type": "CONCEPTUAL",
                            "english_query": "Nepali village illustration",
                        }
                    ],
                }

        generated_image = {
            "image_type": "CONCEPTUAL",
            "url": "/static/generated/recovered.png",
            "prompt": "Nepali village illustration",
        }
        jobs = []
        with (
            patch("routes.vision_routes.LLMArtDirector", FakeDirector),
            patch(
                "routes.vision_routes.generate_conceptual_image",
                side_effect=[RuntimeError("503 UNAVAILABLE"), generated_image],
            ) as generate_image,
        ):
            document = self.client.post("/api/documents", json={}).get_json()["document"]
            failed_saved = None
            for attempt in range(2):
                response = self.client.post(
                    "/api/vision/jobs",
                    json={
                        "text": "नेपालको गाउँमा मानिसहरू मिलेर काम गर्छन्।",
                        "document_id": document["id"],
                    },
                )
                self.assertEqual(response.status_code, 202)
                job = response.get_json()["job"]
                jobs.append(job)
                deadline = time.time() + 5
                while time.time() < deadline:
                    job = self.client.get(
                        f"/api/vision/jobs/{job['id']}"
                    ).get_json()["job"]
                    if job["status"] in {"complete", "failed"}:
                        break
                    time.sleep(0.02)
                self.assertEqual(job["status"], "complete", job.get("error"))
                jobs[-1] = job

                if attempt == 0:
                    failed_saved = self.client.get(
                        f"/api/documents/{document['id']}"
                    ).get_json()["document"]["vision_suggestions"]

        self.assertNotEqual(jobs[0]["id"], jobs[1]["id"])
        self.assertIn(
            "503 UNAVAILABLE",
            jobs[0]["result"]["suggestions"][0]["warnings"][0],
        )
        self.assertEqual(
            jobs[1]["result"]["suggestions"][0]["images"],
            [generated_image],
        )
        self.assertEqual(failed_saved["suggestions"], [])
        self.assertNotIn("503 UNAVAILABLE", str(failed_saved))
        saved = self.client.get(
            f"/api/documents/{document['id']}"
        ).get_json()["document"]["vision_suggestions"]
        self.assertEqual(saved["suggestions"][0]["images"], [generated_image])
        self.assertEqual(generate_image.call_count, 2)

    def test_removing_suggested_images_deletes_only_unreferenced_generated_files(self):
        documents = self.app.extensions["documents"]
        generated_dir = self.app.config["GENERATED_DIR"]
        first = self.client.post("/api/documents", json={}).get_json()["document"]
        second = self.client.post("/api/documents", json={}).get_json()["document"]

        def result(url):
            return {
                "chunks": [{"chunk_id": "chunk_001", "section_context": "Plants", "raw_text": "Plants"}],
                "suggestions": [
                    {
                        "chunk_id": "chunk_001",
                        "prompt": {"image_type": "CONCEPTUAL", "english_query": "plants"},
                        "images": [{"url": url}],
                    }
                ],
            }

        shared_url = "/static/generated/shared.png"
        shared_file = generated_dir / "shared.png"
        shared_file.write_bytes(b"image")
        documents.save_vision_suggestions(first["id"], result(shared_url), generated_dir)
        documents.save_vision_suggestions(second["id"], result(shared_url), generated_dir)

        removed = self.client.delete(
            f"/api/documents/{first['id']}/vision-images",
            json={"url": shared_url},
        )
        self.assertEqual(removed.status_code, 200)
        self.assertTrue(shared_file.exists())
        second_saved = self.client.get(
            f"/api/documents/{second['id']}"
        ).get_json()["document"]
        self.assertEqual(
            second_saved["vision_suggestions"]["suggestions"][0]["images"][0]["url"],
            shared_url,
        )

        removed = self.client.delete(
            f"/api/documents/{second['id']}/vision-images",
            json={"url": shared_url},
        )
        self.assertEqual(removed.status_code, 200)
        self.assertFalse(shared_file.exists())

        embedded_url = "/static/generated/embedded.png"
        embedded_file = generated_dir / "embedded.png"
        embedded_file.write_bytes(b"image")
        documents.save_vision_suggestions(first["id"], result(embedded_url), generated_dir)
        documents.update_document(
            first["id"], "Document", f'<img src="{embedded_url}">', "", None
        )
        removed = self.client.delete(
            f"/api/documents/{first['id']}/vision-images",
            json={"url": embedded_url},
        )
        self.assertEqual(removed.status_code, 200)
        self.assertTrue(embedded_file.exists())

    def test_vision_reanalysis_cleans_up_unreferenced_generated_images(self):
        documents = self.app.extensions["documents"]
        generated_dir = self.app.config["GENERATED_DIR"]
        document = self.client.post("/api/documents", json={}).get_json()["document"]
        previous_url = "/static/generated/previous.png"
        previous_file = generated_dir / "previous.png"
        previous_file.write_bytes(b"image")
        old_result = {
            "chunks": [{"chunk_id": "old", "section_context": "Old", "raw_text": "Old text"}],
            "suggestions": [
                {
                    "chunk_id": "old",
                    "prompt": {"image_type": "CONCEPTUAL", "english_query": "old"},
                    "images": [{"url": previous_url}],
                }
            ],
        }
        documents.save_vision_suggestions(document["id"], old_result, generated_dir)
        new_result = {
            "chunks": [{"chunk_id": "new", "section_context": "New", "raw_text": "New text"}],
            "suggestions": [],
        }
        documents.save_vision_suggestions(document["id"], new_result, generated_dir)
        self.assertFalse(previous_file.exists())

        replaced_url = "/static/generated/replaced.png"
        replaced_file = generated_dir / "replaced.png"
        replaced_file.write_bytes(b"image")
        documents.save_vision_suggestions(
            document["id"],
            {
                **old_result,
                "suggestions": [
                    {
                        **old_result["suggestions"][0],
                        "images": [{"url": replaced_url}],
                    }
                ],
            },
            generated_dir,
            replace_existing=True,
        )
        documents.save_vision_suggestions(
            document["id"], new_result, generated_dir, replace_existing=True
        )
        self.assertFalse(replaced_file.exists())

    def test_reopening_store_removes_previously_persisted_image_api_errors(self):
        documents = self.app.extensions["documents"]
        document = self.client.post("/api/documents", json={}).get_json()["document"]
        old_result = {
            "chunks": [{"chunk_id": "chunk_001"}],
            "suggestions": [
                {
                    "chunk_id": "chunk_001",
                    "images": [],
                    "warnings": ["HTTP 500: generation failed"],
                }
            ],
        }
        with documents._connection() as db:
            db.execute(
                "UPDATE documents SET vision_suggestions = ? WHERE id = ?",
                (json.dumps(old_result), document["id"]),
            )

        reopened = DocumentStore(documents.path).get_document(document["id"])
        self.assertEqual(reopened["vision_suggestions"]["suggestions"], [])
        self.assertNotIn(
            "HTTP 500", json.dumps(reopened["vision_suggestions"])
        )

    def test_background_queue_has_a_capacity_limit(self):
        manager = JobManager(workers=1, max_jobs=1)
        release = Event()
        try:
            manager.submit("slow", {"id": 1}, lambda: release.wait(2))
            with self.assertRaisesRegex(RuntimeError, "at capacity"):
                manager.submit("slow", {"id": 2}, lambda: None)
        finally:
            release.set()


if __name__ == "__main__":
    unittest.main()
