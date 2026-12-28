import hashlib
import json
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable


class JobManager:
    def __init__(
        self, workers: int = 4, cache_seconds: int = 300, max_jobs: int = 256
    ):
        self._pool = ThreadPoolExecutor(
            max_workers=workers, thread_name_prefix="authoring"
        )
        self._cache_seconds = cache_seconds
        self._max_jobs = max_jobs
        self._lock = threading.Lock()
        self._jobs: dict[str, dict[str, Any]] = {}
        self._keys: dict[str, str] = {}

    @staticmethod
    def _key(kind: str, payload: Any) -> str:
        encoded = json.dumps(
            [kind, payload], sort_keys=True, ensure_ascii=False, default=str
        ).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    def submit(
        self,
        kind: str,
        payload: Any,
        work: Callable[[], Any],
        *,
        cache_result: bool = True,
    ) -> dict[str, Any]:
        key = self._key(kind, payload)
        now = time.time()
        with self._lock:
            expired = [
                job_id
                for job_id, job in self._jobs.items()
                if job["status"] not in {"queued", "running"}
                and now - job.get("finished_at", job["created_at"]) >= self._cache_seconds
            ]
            for job_id in expired:
                old_job = self._jobs.pop(job_id)
                if self._keys.get(old_job["key"]) == job_id:
                    del self._keys[old_job["key"]]
            existing_id = self._keys.get(key)
            existing = self._jobs.get(existing_id or "")
            if existing and (
                existing["status"] in {"queued", "running"}
                or (
                    cache_result
                    and now - existing.get("finished_at", existing["created_at"])
                    < self._cache_seconds
                )
            ):
                return self._public(existing)
            while len(self._jobs) >= self._max_jobs:
                finished = [
                    job
                    for job in self._jobs.values()
                    if job["status"] not in {"queued", "running"}
                ]
                if not finished:
                    raise RuntimeError(
                        "Background processing is at capacity. Try again shortly."
                    )
                oldest = min(finished, key=lambda job: job["created_at"])
                del self._jobs[oldest["id"]]
                if self._keys.get(oldest["key"]) == oldest["id"]:
                    del self._keys[oldest["key"]]

            job = {
                "id": uuid.uuid4().hex,
                "key": key,
                "kind": kind,
                "status": "queued",
                "progress": "Queued",
                "created_at": now,
                "result": None,
                "error": None,
                "cache_result": cache_result,
            }
            self._jobs[job["id"]] = job
            self._keys[key] = job["id"]
            self._pool.submit(self._run, job["id"], work)
            return self._public(job)

    def _run(self, job_id: str, work: Callable[[], Any]) -> None:
        with self._lock:
            job = self._jobs[job_id]
            job["status"] = "running"
            job["progress"] = "Working"
        try:
            result = work()
        except Exception as exc:
            with self._lock:
                job["status"] = "failed"
                job["progress"] = "Failed"
                job["error"] = str(exc)
                job["finished_at"] = time.time()
                self._discard_uncached_key(job)
        else:
            with self._lock:
                job["status"] = "complete"
                job["progress"] = "Complete"
                job["result"] = result
                job["finished_at"] = time.time()
                self._discard_uncached_key(job)

    def _discard_uncached_key(self, job: dict[str, Any]) -> None:
        if (
            not job["cache_result"]
            and self._keys.get(job["key"]) == job["id"]
        ):
            del self._keys[job["key"]]

    @staticmethod
    def _public(job: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": job["id"],
            "status": job["status"],
            "progress": job["progress"],
            "result": job["result"],
            "error": job["error"],
        }

    def get(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return self._public(job) if job else None
