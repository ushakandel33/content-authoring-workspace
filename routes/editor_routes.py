import html
import re
import uuid
from html.parser import HTMLParser
from pathlib import Path

import bleach
from bleach.css_sanitizer import CSSSanitizer
from flask import (
    Blueprint,
    Response,
    abort,
    current_app,
    jsonify,
    redirect,
    render_template,
    request,
    send_from_directory,
    url_for,
)
from PIL import Image, UnidentifiedImageError
from werkzeug.utils import secure_filename

editor_bp = Blueprint("editor", __name__)
ALLOWED_TAGS = set(bleach.sanitizer.ALLOWED_TAGS) | {
    "p", "div", "span", "h1", "h2", "h3", "h4", "h5", "h6",
    "blockquote", "ul", "ol", "li", "br", "hr", "img",
    "table", "thead", "tbody", "tr", "th", "td", "del", "u",
}
ALLOWED_ATTRIBUTES = {
    "*": ["style"],
    "a": ["href", "title", "target", "rel"],
    "img": ["src", "alt", "title", "width", "height", "style", "data-align"],
    "th": ["colspan", "rowspan"],
    "td": ["colspan", "rowspan"],
}
CSS_SANITIZER = CSSSanitizer(
    allowed_css_properties={
        "width", "height", "max-width", "text-align", "margin-left",
        "margin-right", "display", "float",
    }
)
CLEANER = bleach.Cleaner(
    tags=ALLOWED_TAGS,
    attributes=ALLOWED_ATTRIBUTES,
    protocols={"http", "https", "mailto"},
    css_sanitizer=CSS_SANITIZER,
    strip=True,
)


class _TextExtractor(HTMLParser):
    BLOCKS = {"p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "li", "tr", "br"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_starttag(self, tag, _attrs):
        if tag in self.BLOCKS:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data):
        self.parts.append(data)


def _plain_text(content: str) -> str:
    extractor = _TextExtractor()
    extractor.feed(content)
    return re.sub(r"[ \t]+\n", "\n", "".join(extractor.parts)).strip()


def _document_store():
    return current_app.extensions["documents"]


def _upload_dir() -> Path:
    return Path(current_app.config["UPLOAD_DIR"])


@editor_bp.get("/")
def index():
    return render_template(
        "home.html", documents=_document_store().list_documents()
    )


@editor_bp.post("/editor/new")
def new_editor_document():
    document = _document_store().create_document(
        "Untitled document", "<p></p>", ""
    )
    return redirect(url_for("editor.open_editor", document_id=document["id"]))


@editor_bp.get("/editor/<document_id>")
def open_editor(document_id):
    if not _document_store().get_document(document_id):
        abort(404)
    return render_template("editor.html", document_id=document_id)


@editor_bp.get("/api/documents")
def list_documents():
    return jsonify({"documents": _document_store().list_documents()})


@editor_bp.post("/api/documents")
def create_document():
    body = request.get_json(silent=True) or {}
    title = str(body.get("title") or "Untitled document").strip()[:120]
    document = _document_store().create_document(
        title or "Untitled document", "<p></p>", ""
    )
    return jsonify({"document": document}), 201


@editor_bp.get("/api/documents/<document_id>")
def get_document(document_id):
    document = _document_store().get_document(document_id)
    if not document:
        return jsonify({"error": "Document not found."}), 404
    return jsonify({"document": document})


@editor_bp.put("/api/documents/<document_id>")
def update_document(document_id):
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify({"error": "A JSON document payload is required."}), 400
    title = str(body.get("title") or "Untitled document").strip()[:120]
    content = body.get("content")
    if not isinstance(content, str):
        return jsonify({"error": "Document content must be HTML text."}), 400
    if len(content) > 1_000_000:
        return jsonify({"error": "Document content exceeds the 1 MB limit."}), 413
    clean_content = CLEANER.clean(content)
    plain_text = _plain_text(clean_content)
    document, conflict = _document_store().update_document(
        document_id,
        title or "Untitled document",
        clean_content,
        plain_text,
        body.get("updated_at"),
    )
    if conflict:
        latest = _document_store().get_document(document_id)
        if not latest:
            return jsonify({"error": "Document not found."}), 404
        return jsonify(
            {"error": "Document changed elsewhere; reload before saving.", "document": latest}
        ), 409
    if not document:
        return jsonify({"error": "Document not found."}), 404
    return jsonify({"document": document})


@editor_bp.delete("/api/documents/<document_id>")
def delete_document(document_id):
    if not _document_store().delete_document(document_id):
        return jsonify({"error": "Document not found."}), 404
    return jsonify({"deleted": True})


@editor_bp.get("/api/documents/<document_id>/export")
def export_document(document_id):
    document = _document_store().get_document(document_id)
    if not document:
        return jsonify({"error": "Document not found."}), 404
    export_format = request.args.get("format", "html").lower()
    safe_title = secure_filename(document["title"]) or "document"
    if export_format == "html":
        payload = (
            "<!doctype html><html lang=\"ne\"><meta charset=\"utf-8\">"
            f"<title>{html.escape(document['title'])}</title>"
            f"<body>{document['content']}</body></html>"
        )
        return Response(
            payload,
            mimetype="text/html; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{safe_title}.html"'},
        )
    if export_format == "txt":
        return Response(
            document["plain_text"],
            mimetype="text/plain; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{safe_title}.txt"'},
        )
    return jsonify({"error": "Supported export formats are html and txt."}), 400


@editor_bp.post("/api/uploads")
def upload_image():
    uploaded = request.files.get("image")
    if uploaded is None or not uploaded.filename:
        return jsonify({"error": "Choose an image to upload."}), 400
    try:
        image = Image.open(uploaded.stream)
        image.verify()
        mime = Image.MIME.get(image.format or "")
    except (UnidentifiedImageError, OSError, ValueError):
        return jsonify({"error": "The uploaded file is not a valid image."}), 400
    if mime not in {"image/png", "image/jpeg", "image/webp", "image/gif"}:
        return jsonify({"error": "Upload a PNG, JPEG, WebP, or GIF image."}), 415
    uploaded.stream.seek(0)
    suffix = {
        "image/png": ".png",
        "image/jpeg": ".jpg",
        "image/webp": ".webp",
        "image/gif": ".gif",
    }[mime]
    stem = Path(secure_filename(uploaded.filename)).stem or "image"
    filename = f"{stem[:40]}-{uuid.uuid4().hex[:12]}{suffix}"
    uploaded.save(_upload_dir() / filename)
    return jsonify({"url": f"/media/uploads/{filename}", "filename": filename}), 201


@editor_bp.get("/media/uploads/<path:filename>")
def serve_upload(filename):
    return send_from_directory(_upload_dir(), filename)


@editor_bp.get("/media/generated/<path:filename>")
def serve_generated(filename):
    return send_from_directory(current_app.config["GENERATED_DIR"], filename)


@editor_bp.get("/media/extracted/<path:filename>")
def serve_extracted(filename):
    root = Path(current_app.config["EXTRACTED_IMAGES_DIR"]).resolve()
    file_path = (root / filename).resolve()
    try:
        file_path.relative_to(root)
    except ValueError:
        abort(404)
    if not file_path.is_file():
        abort(404)
    if file_path.suffix.lower() not in {".jpx", ".jp2", ".j2k", ".jpc", ".tif", ".tiff"}:
        return send_from_directory(file_path.parent, file_path.name)
    png_path = file_path.with_suffix(".png")
    if not png_path.exists():
        try:
            import pymupdf

            pixmap = pymupdf.Pixmap(str(file_path))
            if pixmap.n >= 5:
                pixmap = pymupdf.Pixmap(pymupdf.csRGB, pixmap)
            pixmap.save(str(png_path))
        except (ImportError, RuntimeError, ValueError, OSError):
            try:
                with Image.open(file_path) as image:
                    image.convert("RGB").save(png_path, "PNG")
            except (UnidentifiedImageError, OSError) as exc:
                return jsonify({"error": f"Image format could not be converted: {exc}"}), 415
    return send_from_directory(png_path.parent, png_path.name, mimetype="image/png")
