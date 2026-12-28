import logging
import os
import uuid
from pathlib import Path
from urllib.parse import quote

import requests


logger = logging.getLogger(__name__)

EXTENSIONS = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
}

POLLINATIONS_API_URL = "https://image.pollinations.ai/prompt"


def _extract_valid_image(response: requests.Response) -> tuple[str, bytes]:
    response.raise_for_status()
    mime = response.headers.get("Content-Type", "").split(";")[0].strip().lower()
    if mime not in EXTENSIONS:
        raise RuntimeError(
            f"Image API returned unsupported content type: {mime or 'unknown'}."
        )
    if not response.content:
        raise RuntimeError("Image API returned an empty image.")
    return mime, response.content


def _save_image(
    mime: str, content: bytes, output_dir: Path, english_query: str
) -> dict:
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{uuid.uuid4().hex}{EXTENSIONS[mime]}"
    (output_dir / filename).write_bytes(content)
    return {
        "image_type": "CONCEPTUAL",
        "url": f"/static/generated/{filename}",
        "prompt": english_query,
    }


def _request_pollinations(english_query: str, timeout: int) -> tuple[str, bytes]:
    encoded_prompt = quote(english_query.strip(), safe="")
    url = f"{POLLINATIONS_API_URL}/{encoded_prompt}"
    response = requests.get(
        url,
        # params={"nologo": "true"},
        timeout=timeout,
    )
    return _extract_valid_image(response)


def _request_cloudflare(
    english_query: str,
    image_api_token: str | None,
    api_url: str | None,
    timeout: int,
) -> tuple[str, bytes]:
    token = image_api_token or os.getenv("IMAGE_API_TOKEN")
    if not token:
        raise RuntimeError(
            "Conceptual image generation is not configured. Set IMAGE_API_TOKEN in .env."
        )
    endpoint = api_url or os.getenv(
        "IMAGE_API_URL", "https://image-api.trachitz.workers.dev"
    )
    response = requests.post(
        endpoint,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
        json={"prompt": english_query},
        timeout=timeout,
    )
    return _extract_valid_image(response)


def generate_conceptual_image(
    english_query: str,
    output_dir: Path,
    image_api_token: str | None = None,
    api_url: str | None = None,
    timeout: int = 120,
) -> dict:
    if not english_query.strip():
        raise ValueError("The conceptual image prompt is empty.")

    try:
        mime, content = _request_pollinations(english_query, timeout=timeout)
        return _save_image(mime, content, output_dir, english_query)
    except Exception as exc:
        logger.warning(
            "Pollinations.ai failed (%s). Falling back to Cloudflare Workers AI.",
            exc,
        )

    mime, content = _request_cloudflare(
        english_query=english_query,
        image_api_token=image_api_token,
        api_url=api_url,
        timeout=timeout,
    )
    return _save_image(mime, content, output_dir, english_query)