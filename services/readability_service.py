import json
import threading
from pathlib import Path
from typing import Any

from services.nepali_scorer.scorer import ReadabilityScorer


class ReadabilityService:
    def __init__(self, wordlist_path: Path):
        self.wordlist_path = Path(wordlist_path)
        self._lock = threading.Lock()
        self._mtime: int | None = None
        self._words: dict[str, int] = {}

    def _load_words(self) -> dict[str, int]:
        try:
            mtime = self.wordlist_path.stat().st_mtime_ns
        except OSError as exc:
            raise RuntimeError(f"Readability word list is unavailable: {exc}") from exc
        with self._lock:
            if self._mtime != mtime:
                with self.wordlist_path.open(encoding="utf-8") as file:
                    data = json.load(file)
                if not isinstance(data, dict):
                    raise RuntimeError("Readability word list must be a JSON object.")
                self._words = data
                self._mtime = mtime
            return self._words

    def score(self, text: str, **parameters: Any) -> dict[str, Any]:
        words = self._load_words()
        result = ReadabilityScorer(words).score_text(text, **parameters)
        if "error" in result:
            raise ValueError(result["error"])
        result["wordlist_size"] = len(words)
        return result
