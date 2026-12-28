"""Hierarchical pedagogical chunker for Nepali (Devanagari) text."""

import re
from typing import Dict, List, Tuple


class NepaliPedagogicalChunker:
    """Split headings and pack whole sentences into pedagogical chunks."""

    HEADER_RE = re.compile(r"^\s*(#{1,6})\s+(.+?)\s*#*\s*$")
    SENTENCE_RE = re.compile(r"[^।॥?!]*[।॥?!]+|[^।॥?!]+$")

    def __init__(self, min_words: int = 50, max_words: int = 250):
        if min_words >= max_words:
            raise ValueError("min_words must be smaller than max_words")
        self.min_words = min_words
        self.max_words = max_words

    def split_sections(self, markdown_text: str) -> List[Tuple[str, str]]:
        sections: List[Tuple[str, List[str]]] = [("", [])]
        for line in markdown_text.splitlines():
            match = self.HEADER_RE.match(line)
            if match:
                sections.append((match.group(2).strip(), []))
            else:
                sections[-1][1].append(line)
        return [
            (header, "\n".join(body).strip())
            for header, body in sections
            if "\n".join(body).strip()
        ]

    def split_sentences(self, text: str) -> List[str]:
        sentences = []
        for match in self.SENTENCE_RE.finditer(text):
            sentence = re.sub(r"\s+", " ", match.group(0)).strip()
            if sentence:
                sentences.append(sentence)
        return sentences

    @staticmethod
    def _word_count(text: str) -> int:
        return len(text.split())

    def group_sentences(self, sentences: List[str]) -> List[str]:
        chunks: List[List[str]] = []
        current: List[str] = []
        count = 0
        for sentence in sentences:
            words = self._word_count(sentence)
            if current and count + words > self.max_words:
                chunks.append(current)
                current, count = [], 0
            current.append(sentence)
            count += words
        if current:
            chunks.append(current)

        if len(chunks) >= 2:
            tail_words = sum(self._word_count(s) for s in chunks[-1])
            previous_words = sum(self._word_count(s) for s in chunks[-2])
            if (
                tail_words < self.min_words
                and previous_words + tail_words <= int(self.max_words * 1.2)
            ):
                chunks[-2].extend(chunks.pop())
        return [" ".join(chunk) for chunk in chunks]

    def chunk(self, markdown_text: str) -> List[Dict]:
        results: List[Dict] = []
        for header, body in self.split_sections(markdown_text):
            for raw_text in self.group_sentences(self.split_sentences(body)):
                results.append(
                    {
                        "chunk_id": f"chunk_{len(results) + 1:03d}",
                        "section_context": header or "(No heading)",
                        "raw_text": raw_text,
                        "prompt_ready_text": f"{header}\n\n{raw_text}" if header else raw_text,
                        "word_count": self._word_count(raw_text),
                    }
                )
        return results
