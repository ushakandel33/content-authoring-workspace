import json
import re
import sqlite3
import unicodedata
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _clean_vision_result(result: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(result, dict):
        return result
    cleaned = dict(result)
    cleaned["suggestions"] = []
    for suggestion in result.get("suggestions", []):
        if not isinstance(suggestion, dict) or not suggestion.get("images"):
            continue
        cleaned_suggestion = dict(suggestion)
        cleaned_suggestion["warnings"] = []
        cleaned["suggestions"].append(cleaned_suggestion)
    return cleaned


def _vision_urls(value: Any) -> set[str]:
    urls = set()
    if isinstance(value, dict):
        image_url = value.get("url")
        if isinstance(image_url, str):
            generated_url = _canonical_generated_url(image_url)
            if generated_url:
                urls.add(generated_url)
        for nested in value.values():
            urls.update(_vision_urls(nested))
    elif isinstance(value, list):
        for nested in value:
            urls.update(_vision_urls(nested))
    return urls


def _content_generated_urls(content: str) -> set[str]:
    return set(re.findall(r"/static/generated/[A-Za-z0-9._-]+", content))


def _generated_filename(url: str) -> str | None:
    parsed = urlsplit(url)
    if parsed.scheme or parsed.netloc:
        return None
    prefix = "/static/generated/"
    filename = parsed.path[len(prefix):] if parsed.path.startswith(prefix) else ""
    if not filename or "/" in filename or "\\" in filename or filename in {".", ".."}:
        return None
    return filename


def _canonical_generated_url(url: str) -> str | None:
    filename = _generated_filename(url)
    return f"/static/generated/{filename}" if filename else None


def _merge_vision_results(
    previous: dict[str, Any] | None, next_result: dict[str, Any]
) -> dict[str, Any]:
    if not previous:
        return next_result

    def normalize(value: Any) -> str:
        return " ".join(unicodedata.normalize("NFC", str(value or "")).split())

    previous_chunks: dict[str, list[list[dict[str, Any]]]] = {}
    for chunk in previous.get("chunks", []):
        key = f"{normalize(chunk.get('section_context'))}\0{normalize(chunk.get('raw_text'))}"
        matches = previous_chunks.setdefault(key, [])
        matches.append(
            [
                item
                for item in previous.get("suggestions", [])
                if item.get("chunk_id") == chunk.get("chunk_id")
            ]
        )

    next_suggestions: dict[str, list[dict[str, Any]]] = {}
    for suggestion in next_result.get("suggestions", []):
        next_suggestions.setdefault(suggestion.get("chunk_id"), []).append(suggestion)

    suggestions = []
    for chunk in next_result.get("chunks", []):
        key = f"{normalize(chunk.get('section_context'))}\0{normalize(chunk.get('raw_text'))}"
        matches = previous_chunks.get(key)
        previous_suggestions = matches.pop(0) if matches else []
        chunk_suggestions = previous_suggestions or next_suggestions.get(chunk.get("chunk_id"), [])
        suggestions.extend(
            {**item, "chunk_id": chunk.get("chunk_id")}
            for item in chunk_suggestions
        )
    return {**next_result, "suggestions": suggestions}


class DocumentStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connection() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS documents (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    plain_text TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    vision_suggestions TEXT NOT NULL DEFAULT 'null',
                    vision_selection_suggestions TEXT NOT NULL DEFAULT '[]'
                )
                """
            )
            columns = {
                row["name"]
                for row in db.execute("PRAGMA table_info(documents)").fetchall()
            }
            if "vision_suggestions" not in columns:
                db.execute(
                    "ALTER TABLE documents ADD COLUMN "
                    "vision_suggestions TEXT NOT NULL DEFAULT 'null'"
                )
            if "vision_selection_suggestions" not in columns:
                db.execute(
                    "ALTER TABLE documents ADD COLUMN "
                    "vision_selection_suggestions TEXT NOT NULL DEFAULT '[]'"
                )
            for row in db.execute(
                "SELECT id, vision_suggestions, vision_selection_suggestions FROM documents"
            ).fetchall():
                automatic = _clean_vision_result(json.loads(row["vision_suggestions"]))
                selections = json.loads(row["vision_selection_suggestions"])
                cleaned_selections = []
                for selection in selections:
                    cleaned = dict(selection)
                    cleaned["result"] = _clean_vision_result(selection.get("result"))
                    cleaned_selections.append(cleaned)
                if automatic != json.loads(row["vision_suggestions"]) or cleaned_selections != selections:
                    db.execute(
                        "UPDATE documents SET vision_suggestions = ?, "
                        "vision_selection_suggestions = ? WHERE id = ?",
                        (
                            json.dumps(automatic, ensure_ascii=False),
                            json.dumps(cleaned_selections, ensure_ascii=False),
                            row["id"],
                        ),
                    )

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    @contextmanager
    def _connection(self):
        db = self._connect()
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def _serialize(row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        document = dict(row)
        document["vision_suggestions"] = json.loads(
            document["vision_suggestions"]
        )
        document["vision_selection_suggestions"] = json.loads(
            document["vision_selection_suggestions"]
        )
        return document

    def list_documents(self) -> list[dict[str, Any]]:
        with self._connection() as db:
            rows = db.execute(
                "SELECT id, title, created_at, updated_at FROM documents "
                "ORDER BY updated_at DESC"
            ).fetchall()
        return [dict(row) for row in rows]

    def get_document(self, document_id: str) -> dict[str, Any] | None:
        with self._connection() as db:
            row = db.execute(
                "SELECT * FROM documents WHERE id = ?", (document_id,)
            ).fetchone()
        return self._serialize(row)

    def create_document(
        self, title: str, content: str = "", plain_text: str = ""
    ) -> dict[str, Any]:
        document_id = str(uuid.uuid4())
        now = _now()
        with self._connection() as db:
            db.execute(
                "INSERT INTO documents "
                "(id, title, content, plain_text, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (document_id, title, content, plain_text, now, now),
            )
        return self.get_document(document_id) or {}

    def update_document(
        self,
        document_id: str,
        title: str,
        content: str,
        plain_text: str,
        expected_updated_at: str | None = None,
    ) -> tuple[dict[str, Any] | None, bool]:
        now = _now()
        with self._connection() as db:
            if expected_updated_at:
                cursor = db.execute(
                    "UPDATE documents SET title = ?, content = ?, plain_text = ?, "
                    "updated_at = ? WHERE id = ? AND updated_at = ?",
                    (
                        title,
                        content,
                        plain_text,
                        now,
                        document_id,
                        expected_updated_at,
                    ),
                )
                conflict = cursor.rowcount == 0
            else:
                cursor = db.execute(
                    "UPDATE documents SET title = ?, content = ?, plain_text = ?, "
                    "updated_at = ? WHERE id = ?",
                    (title, content, plain_text, now, document_id),
                )
                conflict = False
            if cursor.rowcount == 0 and not conflict:
                return None, False
        return self.get_document(document_id), conflict

    def delete_document(self, document_id: str) -> bool:
        with self._connection() as db:
            cursor = db.execute(
                "DELETE FROM documents WHERE id = ?", (document_id,)
            )
        return cursor.rowcount > 0

    def save_vision_suggestions(
        self,
        document_id: str,
        suggestions: dict[str, Any],
        generated_dir: Path,
        replace_existing: bool = False,
    ) -> bool:
        cleaned_suggestions = _clean_vision_result(suggestions)
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT vision_suggestions FROM documents WHERE id = ?", (document_id,)
            ).fetchone()
            if row is None:
                return False
            previous = json.loads(row["vision_suggestions"])
            prior_urls = _vision_urls(previous)
            saved_suggestions = (
                cleaned_suggestions
                if replace_existing
                else _clean_vision_result(_merge_vision_results(previous, cleaned_suggestions))
            )
            serialized = json.dumps(saved_suggestions, ensure_ascii=False)
            cursor = db.execute(
                "UPDATE documents SET vision_suggestions = ? WHERE id = ?",
                (serialized, document_id),
            )
            if cursor.rowcount:
                self._delete_unreferenced_generated_files(
                    db, prior_urls - _vision_urls(saved_suggestions), generated_dir
                )
        return cursor.rowcount > 0

    def remove_vision_image(
        self, document_id: str, image_url: str, generated_dir: Path
    ) -> bool:
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT vision_suggestions, vision_selection_suggestions "
                "FROM documents WHERE id = ?",
                (document_id,),
            ).fetchone()
            if row is None:
                return False
            automatic = json.loads(row["vision_suggestions"])
            selections = json.loads(row["vision_selection_suggestions"])

            def remove_from_result(result: Any) -> bool:
                if not isinstance(result, dict):
                    return False
                changed = False
                for suggestion in result.get("suggestions", []):
                    images = suggestion.get("images", [])
                    updated = [image for image in images if image.get("url") != image_url]
                    if len(updated) != len(images):
                        suggestion["images"] = updated
                        changed = True
                result["suggestions"] = [
                    suggestion
                    for suggestion in result.get("suggestions", [])
                    if suggestion.get("images")
                ]
                return changed

            changed = remove_from_result(automatic)
            for selection in selections:
                changed = remove_from_result(selection.get("result")) or changed
            if not changed:
                return False
            db.execute(
                "UPDATE documents SET vision_suggestions = ?, "
                "vision_selection_suggestions = ? WHERE id = ?",
                (
                    json.dumps(automatic, ensure_ascii=False),
                    json.dumps(selections, ensure_ascii=False),
                    document_id,
                ),
            )
            self._delete_unreferenced_generated_files(db, {image_url}, generated_dir)
        return True

    def clear_vision_suggestions(self, document_id: str, generated_dir: Path) -> bool:
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT vision_suggestions FROM documents WHERE id = ?", (document_id,)
            ).fetchone()
            if row is None:
                return False
            previous = json.loads(row["vision_suggestions"])
            db.execute(
                "UPDATE documents SET vision_suggestions = 'null' WHERE id = ?",
                (document_id,),
            )
            self._delete_unreferenced_generated_files(
                db, _vision_urls(previous), generated_dir
            )
        return True

    @staticmethod
    def _delete_unreferenced_generated_files(
        db: sqlite3.Connection, candidates: set[str], generated_dir: Path
    ) -> None:
        if not candidates:
            return
        rows = db.execute(
            "SELECT content, vision_suggestions, vision_selection_suggestions FROM documents"
        ).fetchall()
        referenced = set()
        for row in rows:
            referenced.update(_content_generated_urls(row["content"]))
            referenced.update(_vision_urls(json.loads(row["vision_suggestions"])))
            referenced.update(_vision_urls(json.loads(row["vision_selection_suggestions"])))
        root = Path(generated_dir).resolve()
        normalized_candidates = {
            generated_url
            for url in candidates
            if (generated_url := _canonical_generated_url(url))
        }
        for url in normalized_candidates - referenced:
            filename = _generated_filename(url)
            if filename:
                path = (root / filename).resolve()
                if path.parent == root:
                    path.unlink(missing_ok=True)

    def save_selection_vision_suggestions(
        self,
        document_id: str,
        selection_id: str,
        text: str,
        suggestions: dict[str, Any],
        generated_dir: Path,
    ) -> bool:
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT vision_selection_suggestions FROM documents WHERE id = ?",
                (document_id,),
            ).fetchone()
            if row is None:
                return False
            selections = json.loads(row["vision_selection_suggestions"])
            prior_urls = _vision_urls(selections)
            selection = {
                "id": selection_id,
                "text": text,
                "result": _clean_vision_result(suggestions),
            }
            for index, existing in enumerate(selections):
                if existing["id"] == selection_id:
                    selections[index] = selection
                    break
            else:
                selections.append(selection)
            db.execute(
                "UPDATE documents SET vision_selection_suggestions = ? WHERE id = ?",
                (json.dumps(selections, ensure_ascii=False), document_id),
            )
            self._delete_unreferenced_generated_files(
                db, prior_urls - _vision_urls(selections), generated_dir
            )
        return True

    def remove_selection_vision_suggestions(
        self, document_id: str, selection_id: str, generated_dir: Path
    ) -> bool:
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT vision_selection_suggestions FROM documents WHERE id = ?",
                (document_id,),
            ).fetchone()
            if row is None:
                return False
            selections = json.loads(row["vision_selection_suggestions"])
            prior_urls = _vision_urls(selections)
            updated = [item for item in selections if item["id"] != selection_id]
            if len(updated) == len(selections):
                return False
            db.execute(
                "UPDATE documents SET vision_selection_suggestions = ? WHERE id = ?",
                (json.dumps(updated, ensure_ascii=False), document_id),
            )
            self._delete_unreferenced_generated_files(
                db, prior_urls - _vision_urls(updated), generated_dir
            )
        return True
