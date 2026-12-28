from flask import Blueprint, current_app, jsonify, request

assistant_bp = Blueprint("assistant", __name__)


@assistant_bp.post("/api/assistant/jobs")
def submit_assistant_job():
    body = request.get_json(silent=True) or {}
    task = body.get("task")
    text = body.get("text")
    context = body.get("context", "")
    custom_instruction = body.get("custom_instruction", "")
    if not isinstance(task, str) or not isinstance(text, str):
        return jsonify({"error": "Provide an assistant task and text."}), 400
    if not isinstance(custom_instruction, str):
        return jsonify({"error": "Custom instruction must be text."}), 400
    if len(custom_instruction) > 1000:
        return jsonify({"error": "Custom instruction is limited to 1,000 characters."}), 413
    if task == "custom" and not custom_instruction.strip():
        return jsonify({"error": "Provide a custom instruction."}), 400
    if len(text) > 12_000 or not isinstance(context, str):
        return jsonify({"error": "Selected text or context is invalid or too long."}), 413
    if len(context) > 12_000:
        return jsonify({"error": "Context is limited to 12,000 characters."}), 413
    assistant = current_app.extensions["assistant"]
    try:
        job = current_app.extensions["jobs"].submit(
            "assistant",
            {
                "task": task,
                "text": text,
                "context": context,
                "custom_instruction": custom_instruction,
            },
            lambda: assistant.run(task, text, context, custom_instruction),
        )
    except RuntimeError as exc:
        return jsonify({"error": str(exc)}), 503
    return jsonify({"job": job}), 202


@assistant_bp.get("/api/assistant/jobs/<job_id>")
def get_assistant_job(job_id):
    job = current_app.extensions["jobs"].get(job_id)
    if not job:
        return jsonify({"error": "Assistant job not found."}), 404
    return jsonify({"job": job})
