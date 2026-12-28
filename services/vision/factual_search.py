import hashlib
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path, PureWindowsPath
from urllib.parse import urlparse

import requests

logger = logging.getLogger(__name__)
HEADERS = {"User-Agent": "NepaliContentAuthoringWorkspace/1.0 (educational tool)"}

MAX_QUERY_ATTEMPTS = 3
MAX_KEYWORDS = 4
# Text after these usually lists details that image titles rarely contain.
DETAIL_SEPARATOR = re.compile(
    r"[,:;(]|\b(?:with|showing|including|featuring|highlighting|illustrating|depicting)\b",
    re.IGNORECASE,
)
FILLER_WORDS = frozenset(
    "a an the of in on at for to from by and or its their "
    "labeled labelled detailed simple clear educational "
    "diagram illustration image picture photo photograph".split()
)
VISUAL_WORDS = frozenset(
    "map diagram chart graph photo photograph picture illustration".split()
)


class FactualImageSearch:
    def __init__(self, persist_dir: Path, extracted_dir: Path, enabled: bool = True):
        self.persist_dir = Path(persist_dir)
        self.extracted_dir = Path(extracted_dir)
        self.persist_dir.mkdir(parents=True, exist_ok=True)
        self.extracted_dir.mkdir(parents=True, exist_ok=True)
        self._collection = None
        self._client = None
        self._model = None
        self._availability_error: str | None = None
        if not enabled:
            self._availability_error = "Local ChromaDB is disabled by configuration."
            return
        try:
            import chromadb

            self._client = chromadb.PersistentClient(path=str(self.persist_dir))
            names = {
                collection.name if hasattr(collection, "name") else str(collection)
                for collection in self._client.list_collections()
            }
            if "factual_diagrams" in names:
                self._collection = self._client.get_collection("factual_diagrams")
            elif "textbook_images" in names:
                self._collection = self._client.get_collection("textbook_images")
            else:
                self._collection = self._client.get_or_create_collection(
                    name="factual_diagrams", metadata={"hnsw:space": "cosine"}
                )
        except ImportError:
            self._availability_error = (
                "Optional ChromaDB packages are not installed; external image search remains available."
            )
        except Exception as exc:
            self._availability_error = f"Workspace ChromaDB is unavailable: {exc}"
            logger.warning("%s", self._availability_error)

    def _embedding_model(self):
        if self._model is None:
            try:
                from sentence_transformers import SentenceTransformer
            except ImportError as exc:
                raise RuntimeError(
                    "Install chromadb and sentence-transformers to use the local image cache."
                ) from exc
            self._model = SentenceTransformer("clip-ViT-B-32")
        return self._model

    def _search_local(self, query: str, count: int = 4) -> list[dict]:
        if self._collection is None or self._collection.count() == 0:
            return []
        embeddings = self._embedding_model().encode(
            [query], normalize_embeddings=True
        )
        result = self._collection.query(
            query_embeddings=embeddings.tolist(),
            n_results=min(count, self._collection.count()),
            include=["metadatas", "distances", "documents"],
        )
        hits = []
        for item_id, metadata, distance, document in zip(
            result["ids"][0],
            result["metadatas"][0],
            result["distances"][0],
            result["documents"][0],
        ):
            file_path = metadata.get("file_path")
            if file_path:
                resolved = self._resolve_extracted_image(file_path)
                if resolved is None:
                    continue
                path, relative = resolved
                if not path.is_file():
                    continue
                url = "/media/extracted/" + relative.as_posix()
            else:
                url = metadata.get("url", "")
                if not _is_http_url(url):
                    continue
            similarity = 1.0 - float(distance)
            if similarity < 0.3:
                continue
            hits.append(
                {
                    "id": item_id,
                    "title": metadata.get("title") or document or query,
                    "url": url,
                    "thumbnail": url,
                    "source_badge": "Workspace ChromaDB",
                    "similarity": round(similarity, 3),
                    "attribution": metadata.get("attribution", ""),
                    "landing_url": metadata.get("landing_url", url),
                    "prompt": document or query,
                }
            )
        return hits

    def _resolve_extracted_image(
        self, file_path: str
    ) -> tuple[Path, Path] | None:
        extracted_root = self.extracted_dir.resolve()
        path = Path(file_path).resolve()
        try:
            relative = path.relative_to(extracted_root)
        except ValueError:
            stored_parts = PureWindowsPath(file_path).parts
            marker = next(
                (
                    index
                    for index, part in enumerate(stored_parts)
                    if part.casefold() == self.extracted_dir.name.casefold()
                ),
                None,
            )
            if marker is None or marker == len(stored_parts) - 1:
                return None
            path = extracted_root.joinpath(*stored_parts[marker + 1 :]).resolve()
            try:
                relative = path.relative_to(extracted_root)
            except ValueError:
                return None
        if not path.is_file():
            return None
        return path, relative

    @staticmethod
    def _openverse(query: str, limit: int = 2) -> list[dict]:
        response = requests.get(
            "https://api.openverse.org/v1/images/",
            params={"q": query, "page_size": limit},
            headers=HEADERS,
            timeout=15,
        )
        response.raise_for_status()
        images = []
        for item in response.json().get("results", []):
            url = item.get("url")
            if not _is_http_url(url):
                continue
            images.append(
                {
                    "id": "ov_" + hashlib.sha256(url.encode()).hexdigest()[:12],
                    "title": item.get("title") or query,
                    "url": url,
                    "thumbnail": item.get("thumbnail") or url,
                    "source_badge": "External API",
                    "provider": "Openverse",
                    "attribution": (
                        f"{item.get('creator') or 'Unknown'} - "
                        f"{item.get('license', '')} {item.get('license_version') or ''}"
                    ).strip(),
                    "landing_url": item.get("foreign_landing_url", ""),
                    "prompt": query,
                }
            )
        return images

    @staticmethod
    def _wikimedia(query: str, limit: int = 2) -> list[dict]:
        has_visual_word = VISUAL_WORDS & set(query.casefold().split())
        subject = query if has_visual_word else f"{query} diagram"
        response = requests.get(
            "https://commons.wikimedia.org/w/api.php",
            params={
                "action": "query",
                "format": "json",
                "generator": "search",
                "gsrsearch": f"{subject} filetype:bitmap|drawing",
                "gsrnamespace": 6,
                "gsrlimit": limit,
                "prop": "imageinfo",
                "iiprop": "url|extmetadata",
                "iiurlwidth": 600,
            },
            headers=HEADERS,
            timeout=15,
        )
        response.raise_for_status()
        pages = (response.json().get("query") or {}).get("pages", {})
        images = []
        for page in sorted(pages.values(), key=lambda item: item.get("index", 0)):
            info = (page.get("imageinfo") or [{}])[0]
            url = info.get("url")
            if not _is_http_url(url):
                continue
            metadata = info.get("extmetadata") or {}
            images.append(
                {
                    "id": "wm_" + hashlib.sha256(url.encode()).hexdigest()[:12],
                    "title": page.get("title", "").replace("File:", "") or query,
                    "url": url,
                    "thumbnail": info.get("thumburl") or url,
                    "source_badge": "External API",
                    "provider": "Wikimedia Commons",
                    "attribution": (metadata.get("LicenseShortName") or {}).get(
                        "value", ""
                    ),
                    "landing_url": info.get("descriptionurl", ""),
                    "prompt": query,
                }
            )
        return images

    @staticmethod
    def _search_with_retries(search, query: str) -> list[dict]:
        """Retry with shorter queries on empty results; errors are not retried."""
        for attempt in _query_attempts(query):
            images = search(attempt)
            if images:
                return [{**image, "prompt": query} for image in images]
        return []

    def acquire(self, query: str) -> dict:
        if not query.strip():
            raise ValueError("The factual image query is empty.")
        images = []
        warnings = []
        try:
            images.extend(self._search_local(query))
        except Exception as exc:
            warnings.append(f"Local image search failed: {exc}")
            logger.warning("Local image search failed: %s", exc)
        seen = {image["url"] for image in images}
        with ThreadPoolExecutor(max_workers=2) as pool:
            requests_by_provider = {
                pool.submit(self._search_with_retries, self._openverse, query): "Openverse",
                pool.submit(self._search_with_retries, self._wikimedia, query): "Wikimedia Commons",
            }
            for future, provider in requests_by_provider.items():
                try:
                    for image in future.result():
                        if image["url"] not in seen:
                            seen.add(image["url"])
                            images.append(image)
                except Exception as exc:
                    warnings.append(f"{provider} search failed: {exc}")
                    logger.warning("%s image search failed: %s", provider, exc)
        if self._availability_error:
            warnings.append(self._availability_error)
        return {"images": images[:8], "warnings": warnings}

    def cache_approved(
        self,
        image_id: str,
        prompt: str,
        url: str,
        title: str = "",
        attribution: str = "",
        landing_url: str = "",
    ) -> None:
        if self._collection is None:
            raise RuntimeError(
                self._availability_error or "Workspace ChromaDB is unavailable."
            )
        if not _is_http_url(url) or not image_id.strip() or not prompt.strip():
            raise ValueError("A valid image id, prompt, and http(s) URL are required.")
        embeddings = self._embedding_model().encode(
            [prompt], normalize_embeddings=True
        )
        self._collection.upsert(
            ids=[image_id],
            embeddings=embeddings.tolist(),
            documents=[prompt],
            metadatas=[
                {
                    "url": url,
                    "origin": "approved_external",
                    "title": title,
                    "attribution": attribution,
                    "landing_url": landing_url,
                }
            ],
        )


def _query_attempts(query: str) -> list[str]:
    """Return the query followed by progressively shorter versions of it."""
    query = " ".join(query.split())
    head = DETAIL_SEPARATOR.split(query, maxsplit=1)[0].strip()
    if len(head.split()) < 2:
        head = query
    words = [word.strip(".,:;()\"'") for word in head.split()]
    keywords = [word for word in words if word and word.casefold() not in FILLER_WORDS]
    candidates = [head]
    if len(keywords) >= 2:
        candidates.append(" ".join(keywords[:MAX_KEYWORDS]))
    attempts = [query]
    for candidate in candidates:
        if len(candidate.split()) < len(attempts[-1].split()):
            attempts.append(candidate)
    return attempts[:MAX_QUERY_ATTEMPTS]


def _is_http_url(value: str | None) -> bool:
    if not value:
        return False
    parsed = urlparse(value)
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)

