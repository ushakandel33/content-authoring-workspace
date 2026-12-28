from flask import Flask, jsonify, render_template, request
from werkzeug.exceptions import RequestEntityTooLarge

from config import Config
from routes.assistant_routes import assistant_bp
from routes.editor_routes import editor_bp
from routes.readability_routes import readability_bp
from routes.vision_routes import vision_bp
from services.assistant_service import AssistantService
from services.documents import DocumentStore
from services.job_manager import JobManager
from services.readability_service import ReadabilityService
from services.vision.factual_search import FactualImageSearch


def create_app(test_config: dict | None = None) -> Flask:
    app = Flask(__name__)
    app.config.from_object(Config)
    if test_config:
        app.config.update(test_config)
    for key in ("DATA_DIR", "UPLOAD_DIR", "GENERATED_DIR", "CHROMA_DIR"):
        app.config[key] = app.config[key].__class__(app.config[key])
    app.config["DATA_DIR"].mkdir(parents=True, exist_ok=True)
    app.config["UPLOAD_DIR"].mkdir(parents=True, exist_ok=True)
    app.config["GENERATED_DIR"].mkdir(parents=True, exist_ok=True)
    app.extensions["documents"] = DocumentStore(app.config["DATABASE_PATH"])
    app.extensions["jobs"] = JobManager(
        workers=app.config["JOB_WORKERS"], max_jobs=app.config["MAX_JOBS"]
    )
    app.extensions["readability"] = ReadabilityService(app.config["WORDLIST_PATH"])
    app.extensions["assistant"] = AssistantService(
        app.config.get("GEMINI_API_KEY"), app.config["GEMINI_MODEL"]
    )
    app.extensions["factual_search"] = FactualImageSearch(
        app.config["CHROMA_DIR"],
        app.config["EXTRACTED_IMAGES_DIR"],
        enabled=app.config["ENABLE_CHROMA"],
    )
    for blueprint in (editor_bp, readability_bp, vision_bp, assistant_bp):
        app.register_blueprint(blueprint)

    @app.errorhandler(RequestEntityTooLarge)
    def request_too_large(_error):
        limit_mb = app.config["MAX_CONTENT_LENGTH"] // (1024 * 1024)
        return jsonify(
            {"error": f"Request is too large. Maximum size is {limit_mb} MB."}
        ), 413

    @app.get("/health")
    def health():
        return jsonify({"status": "ok"})

    return app


app = create_app()


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)
