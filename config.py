import os
import secrets
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


class Config:
    SECRET_KEY = os.getenv("FLASK_SECRET_KEY") or secrets.token_hex(32)
    DATA_DIR = Path(os.getenv("DATA_DIR", BASE_DIR / "data")).resolve()
    DATABASE_PATH = Path(
        os.getenv("DATABASE_PATH", DATA_DIR / "workspace.sqlite3")
    )
    if not DATABASE_PATH.is_absolute():
        DATABASE_PATH = BASE_DIR / DATABASE_PATH
    UPLOAD_DIR = BASE_DIR / "static" / "uploads"
    GENERATED_DIR = BASE_DIR / "static" / "generated"
    CHROMA_DIR = DATA_DIR / "chroma_store"
    EXTRACTED_IMAGES_DIR = CHROMA_DIR / "extracted_images"
    ENABLE_CHROMA = os.getenv("ENABLE_CHROMA", "true").lower() == "true"
    WORDLIST_PATH = DATA_DIR / "words_by_grade.json"
    GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
    GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    IMAGE_API_TOKEN = os.getenv("IMAGE_API_TOKEN")
    IMAGE_API_URL = os.getenv(
        "IMAGE_API_URL", "https://image-api.trachitz.workers.dev"
    )
    MAX_CONTENT_LENGTH = int(os.getenv("MAX_UPLOAD_MB", "8")) * 1024 * 1024
    JOB_WORKERS = 4
    MAX_JOBS = 256
    JSON_SORT_KEYS = False
