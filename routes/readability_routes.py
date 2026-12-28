import math

from flask import Blueprint, current_app, jsonify, request

readability_bp = Blueprint("readability", __name__)
WEIGHT_PARAMETERS = {"w1", "w2", "w3", "alpha", "beta", "gamma"}
ALLOWED_PARAMETERS = WEIGHT_PARAMETERS | {"threshold", "fallback_grade"}


@readability_bp.post("/api/readability/jobs")
def submit_readability():
    body = request.get_json(silent=True) or {}
    text = body.get("text")
    if not isinstance(text, str) or not text.strip():
        return jsonify({"error": "Provide Nepali text to analyze."}), 400
    if len(text) > 50_000:
        return jsonify({"error": "Readability analysis is limited to 50,000 characters."}), 413
    parameters = body.get("parameters") or {}
    if not isinstance(parameters, dict):
        return jsonify({"error": "Readability parameters must be an object."}), 400
    unknown = set(parameters) - ALLOWED_PARAMETERS
    if unknown:
        return jsonify({"error": "Unsupported readability parameter."}), 400
    for name, value in parameters.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return jsonify({"error": f"{name} must be a number."}), 400
        if not math.isfinite(value):
            return jsonify({"error": f"{name} must be finite."}), 400
        if name in WEIGHT_PARAMETERS and not 0 <= value <= 1:
            return jsonify({"error": f"{name} must be between 0 and 1."}), 400
        if name == "threshold" and not 0 <= value <= 100:
            return jsonify({"error": "threshold must be between 0 and 100."}), 400
        if name == "fallback_grade" and (
            int(value) != value or not 1 <= value <= 12
        ):
            return jsonify({"error": "fallback_grade must be an integer from 1 to 12."}), 400
    jobs = current_app.extensions["jobs"]
    service = current_app.extensions["readability"]
    try:
        job = jobs.submit(
            "readability",
            {"text": text, "parameters": parameters},
            lambda: service.score(text, **parameters),
        )
    except RuntimeError as exc:
        return jsonify({"error": str(exc)}), 503
    return jsonify({"job": job}), 202


@readability_bp.get("/api/readability/jobs/<job_id>")
def get_readability_job(job_id):
    job = current_app.extensions["jobs"].get(job_id)
    if not job:
        return jsonify({"error": "Analysis job not found."}), 404
    return jsonify({"job": job})
