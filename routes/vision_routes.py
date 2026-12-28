import time
from concurrent.futures import ThreadPoolExecutor

from flask import Blueprint, current_app, jsonify, request

from services.vision.chunker import NepaliPedagogicalChunker
from services.vision.conceptual_generator import generate_conceptual_image
from services.vision.llm_director import LLMArtDirector

vision_bp = Blueprint("vision", __name__)
_chunker = NepaliPedagogicalChunker(min_words=80, max_words=250)


def _process_vision(
    text: str,
    grade: str,
    config: dict,
    factual_search,
    require_image: bool = False,
) -> dict:
    chunks = _chunker.chunk(text)
    if not chunks and text.strip():
        chunks = [
            {
                "chunk_id": "chunk_001",
                "section_context": "Selected passage",
                "raw_text": text.strip(),
                "prompt_ready_text": text.strip(),
                "word_count": len(text.split()),
            }
        ]
    if not chunks:
        raise ValueError("No content found to analyze for image suggestions.")
    director = LLMArtDirector(
        config.get("GEMINI_API_KEY") or "", config["GEMINI_MODEL"]
    )

    def plan(chunk):
        if require_image:
            chunk["plan"] = director.plan_images(
                chunk["prompt_ready_text"], grade, require_image=True
            )
        else:
            chunk["plan"] = director.plan_images(chunk["prompt_ready_text"], grade)
        return chunk

    with ThreadPoolExecutor(max_workers=min(4, len(chunks))) as pool:
        planned = list(pool.map(plan, chunks))
    tasks = [
        (chunk, prompt)
        for chunk in planned
        for prompt in chunk["plan"]["image_prompts"]
    ]

    def acquire(task):
        chunk, prompt = task
        try:
            image_type = prompt["image_type"]
            query = prompt["english_query"]
            if image_type == "CONCEPTUAL":
                result = generate_conceptual_image(
                    query,
                    config["GENERATED_DIR"],
                    config.get("IMAGE_API_TOKEN"),
                    config.get("IMAGE_API_URL"),
                )
                images, warnings = [result], []
            else:
                factual = factual_search.acquire(query)
                images, warnings = factual["images"], factual["warnings"]
            return {
                "chunk_id": chunk["chunk_id"],
                "prompt": prompt,
                "images": images,
                "warnings": warnings,
                "retrieved_at": time.time(),
            }
        except Exception as exc:
            return {
                "chunk_id": chunk["chunk_id"],
                "prompt": prompt,
                "images": [],
                "warnings": [str(exc)],
                "retrieved_at": time.time(),
            }

    with ThreadPoolExecutor(max_workers=min(4, max(len(tasks), 1))) as pool:
        suggestions = list(pool.map(acquire, tasks))
    return {
        "grade": grade,
        "chunks": planned,
        "suggestions": suggestions,
        "retrieved_at": time.time(),
    }


@vision_bp.post("/api/vision/jobs")
def submit_vision_job():
    body = request.get_json(silent=True) or {}
    text = body.get("text")
    grade = str(body.get("grade") or "Grade 5").strip()
    if not isinstance(text, str) or not text.strip():
        return jsonify({"error": "Provide document text for image suggestions."}), 400
    if len(text) > 50_000:
        return jsonify({"error": "Vision analysis is limited to 50,000 characters."}), 413
    document_id = body.get("document_id")
    selection_id = body.get("selection_id")
    replace_existing = body.get("replace_existing", False)
    if not isinstance(replace_existing, bool):
        return jsonify({"error": "replace_existing must be a boolean."}), 400
    if selection_id is not None and (
        not isinstance(selection_id, str) or not selection_id.strip()
    ):
        return jsonify({"error": "A valid selection ID is required."}), 400
    documents = current_app.extensions["documents"]
    if document_id is not None:
        if not isinstance(document_id, str) or not document_id.strip():
            return jsonify({"error": "A valid document ID is required."}), 400
        if not documents.get_document(document_id):
            return jsonify({"error": "Document not found."}), 404
    app = current_app._get_current_object()
    config = dict(app.config)
    factual_search = app.extensions["factual_search"]

    def process_and_save():
        result = _process_vision(
            text,
            grade,
            config,
            factual_search,
            require_image=selection_id is not None,
        )
        if document_id is not None:
            if selection_id is not None:
                documents.save_selection_vision_suggestions(
                    document_id,
                    selection_id,
                    text,
                    result,
                    config["GENERATED_DIR"],
                )
            else:
                documents.save_vision_suggestions(
                    document_id,
                    result,
                    config["GENERATED_DIR"],
                    replace_existing=replace_existing,
                )
        return result

    try:
        job = app.extensions["jobs"].submit(
            "vision",
            {"text": text, "grade": grade, "document_id": document_id},
            process_and_save,
            cache_result=False,
        )
    except RuntimeError as exc:
        return jsonify({"error": str(exc)}), 503
    return jsonify({"job": job}), 202


@vision_bp.get("/api/vision/jobs/<job_id>")
def get_vision_job(job_id):
    job = current_app.extensions["jobs"].get(job_id)
    if not job:
        return jsonify({"error": "Vision job not found."}), 404
    return jsonify({"job": job})


@vision_bp.delete(
    "/api/documents/<document_id>/vision-selection-suggestions/<selection_id>"
)
def delete_selection_vision_suggestions(document_id, selection_id):
    documents = current_app.extensions["documents"]
    generated_dir = current_app.config["GENERATED_DIR"]
    if not documents.get_document(document_id):
        return jsonify({"error": "Document not found."}), 404
    if not documents.remove_selection_vision_suggestions(
        document_id, selection_id, generated_dir
    ):
        return jsonify({"error": "Selection suggestions not found."}), 404
    return jsonify({"deleted": True})


@vision_bp.delete("/api/documents/<document_id>/vision-images")
def delete_vision_image(document_id):
    body = request.get_json(silent=True) or {}
    image_url = body.get("url")
    if not isinstance(image_url, str) or not image_url.strip():
        return jsonify({"error": "An image URL is required."}), 400
    documents = current_app.extensions["documents"]
    if not documents.get_document(document_id):
        return jsonify({"error": "Document not found."}), 404
    if not documents.remove_vision_image(
        document_id, image_url, current_app.config["GENERATED_DIR"]
    ):
        return jsonify({"error": "Image suggestion not found."}), 404
    return jsonify({"deleted": True})


@vision_bp.delete("/api/documents/<document_id>/vision-suggestions")
def delete_vision_suggestions(document_id):
    documents = current_app.extensions["documents"]
    if not documents.clear_vision_suggestions(
        document_id, current_app.config["GENERATED_DIR"]
    ):
        return jsonify({"error": "Document not found."}), 404
    return jsonify({"deleted": True})


@vision_bp.post("/api/vision/cache")
def cache_image():
    body = request.get_json(silent=True) or {}
    required = ("id", "prompt", "url")
    if any(not isinstance(body.get(key), str) or not body[key].strip() for key in required):
        return jsonify({"error": "Image id, prompt, and URL are required."}), 400
    try:
        current_app.extensions["factual_search"].cache_approved(
            body["id"],
            body["prompt"],
            body["url"],
            body.get("title", ""),
            body.get("attribution", ""),
            body.get("landing_url", ""),
        )
    except Exception as exc:
        return jsonify({"error": str(exc)}), 503
    return jsonify({"cached": True})
