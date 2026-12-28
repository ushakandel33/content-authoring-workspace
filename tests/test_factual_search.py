import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock

from services.vision.factual_search import FactualImageSearch, _query_attempts


class FactualImageSearchTests(unittest.TestCase):
    def make_search(self, extracted_dir: Path, file_path: str) -> FactualImageSearch:
        search = FactualImageSearch.__new__(FactualImageSearch)
        search.extracted_dir = extracted_dir
        search._model = Mock()
        search._model.encode.return_value = SimpleNamespace(
            tolist=lambda: [[0.1, 0.2]]
        )
        search._collection = Mock()
        search._collection.count.return_value = 1
        search._collection.query.return_value = {
            "ids": [["image-1"]],
            "metadatas": [[{"file_path": file_path}]],
            "distances": [[0.2]],
            "documents": [["cell diagram"]],
        }
        return search

    def test_search_rebases_legacy_extracted_image_path(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            extracted_dir = root / "extracted_images"
            image = extracted_dir / "im" / "cell.png"
            image.parent.mkdir(parents=True)
            image.write_bytes(b"image")
            stored_path = (
                r"C:\legacy-workspace\chroma_store\extracted_images\im\cell.png"
            )
            search = self.make_search(extracted_dir, stored_path)

            results = search._search_local("plant cell")

            self.assertEqual(len(results), 1)
            self.assertEqual(results[0]["url"], "/media/extracted/im/cell.png")

    def test_search_does_not_serve_files_outside_extracted_directory(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            extracted_dir = root / "extracted_images"
            extracted_dir.mkdir()
            outside_image = root / "private.png"
            outside_image.write_bytes(b"image")
            search = self.make_search(extracted_dir, str(outside_image))

            self.assertEqual(search._search_local("plant cell"), [])

    def test_query_attempts_get_shorter(self):
        self.assertEqual(
            _query_attempts("Nepal political map with seven provinces and major cities"),
            [
                "Nepal political map with seven provinces and major cities",
                "Nepal political map",
            ],
        )
        self.assertEqual(
            _query_attempts("Labeled diagram of the human digestive system showing organs"),
            [
                "Labeled diagram of the human digestive system showing organs",
                "Labeled diagram of the human digestive system",
                "human digestive system",
            ],
        )
        self.assertEqual(_query_attempts("Kathmandu, Nepal"), ["Kathmandu, Nepal"])

    def test_retries_only_until_images_are_found(self):
        query = "Nepal political map with seven provinces"
        provider = Mock(side_effect=[[], [{"url": "u", "prompt": "short"}]])
        images = FactualImageSearch._search_with_retries(provider, query)
        self.assertEqual(images, [{"url": "u", "prompt": query}])
        self.assertEqual(
            [call.args[0] for call in provider.call_args_list],
            [query, "Nepal political map"],
        )

    def test_provider_errors_are_not_retried(self):
        provider = Mock(side_effect=RuntimeError("429"))
        with self.assertRaises(RuntimeError):
            FactualImageSearch._search_with_retries(provider, "Nepal map with cities")
        provider.assert_called_once()


if __name__ == "__main__":
    unittest.main()
