import os
from dotenv import load_dotenv

load_dotenv()

BASE_DIR = os.path.abspath(os.path.dirname(__file__))


class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY", "putevoditel-secret-key-change-in-production")
    SQLALCHEMY_DATABASE_URI = f"sqlite:///{os.path.join(BASE_DIR, 'data', 'putevoditel.db')}"
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    UPLOAD_FOLDER = os.path.join(BASE_DIR, "uploads")
    CHROMA_PATH = os.path.join(BASE_DIR, "data", "chroma")
    MAX_CONTENT_LENGTH = 50 * 1024 * 1024  # 50 MB
    ALLOWED_EXTENSIONS = {"pdf", "docx", "doc", "txt", "xlsx", "xls"}

    # Defaults stored in DB, these are fallbacks
    ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")
    TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    CLAUDE_MODEL = os.environ.get("CLAUDE_MODEL", "claude-sonnet-4-6")
    EMBED_MODEL = os.environ.get("EMBED_MODEL", "all-MiniLM-L6-v2")
    CHUNK_SIZE = int(os.environ.get("CHUNK_SIZE", "800"))
    CHUNK_OVERLAP = int(os.environ.get("CHUNK_OVERLAP", "100"))
    TOP_K_RESULTS = int(os.environ.get("TOP_K_RESULTS", "5"))
