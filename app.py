import os
import uuid
import json
import logging
from datetime import datetime, timedelta
from functools import wraps

from flask import (
    Flask, render_template, redirect, url_for, request,
    flash, session, jsonify, send_from_directory, abort
)
from flask_login import (
    LoginManager, login_user, logout_user, login_required, current_user
)
from werkzeug.utils import secure_filename

from config import Config
from models import db, AdminUser, TelegramUser, Document, ChatHistory, TelegramMessage, AppSetting

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

import json as _json

app = Flask(__name__)
app.config.from_object(Config)

os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)
_db_path = app.config["SQLALCHEMY_DATABASE_URI"].split("///")[1]
os.makedirs(os.path.dirname(_db_path), exist_ok=True)

db.init_app(app)

@app.template_filter("from_json")
def from_json_filter(value):
    try:
        return _json.loads(value) if value else []
    except Exception:
        return []

login_manager = LoginManager(app)
login_manager.login_view = "login"
login_manager.login_message = "Пожалуйста, войдите в систему."
login_manager.login_message_category = "warning"


@login_manager.user_loader
def load_user(user_id):
    return AdminUser.query.get(int(user_id))


def allowed_file(filename):
    return (
        "." in filename
        and filename.rsplit(".", 1)[1].lower() in app.config["ALLOWED_EXTENSIONS"]
    )


def get_setting(key, default=""):
    val = AppSetting.get(key)
    if val is None:
        return app.config.__class__.__dict__.get(key, default)
    return val


# ─── Auth ────────────────────────────────────────────────────────────────────

@app.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("dashboard"))
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        user = AdminUser.query.filter_by(username=username).first()
        if user and user.check_password(password):
            login_user(user, remember=True)
            return redirect(request.args.get("next") or url_for("dashboard"))
        flash("Неверный логин или пароль.", "danger")
    return render_template("login.html")


@app.route("/logout")
@login_required
def logout():
    logout_user()
    return redirect(url_for("login"))


# ─── Dashboard ───────────────────────────────────────────────────────────────

@app.route("/")
@login_required
def dashboard():
    from utils.vector_store import get_collection_count
    stats = {
        "documents": Document.query.filter_by(is_indexed=True).count(),
        "total_docs": Document.query.count(),
        "tg_users": TelegramUser.query.filter_by(is_active=True).count(),
        "chunks": get_collection_count(app.config["CHROMA_PATH"]),
        "messages_today": TelegramMessage.query.filter(
            TelegramMessage.created_at >= datetime.utcnow().replace(hour=0, minute=0, second=0)
        ).count(),
        "total_messages": TelegramMessage.query.count(),
    }
    recent_messages = TelegramMessage.query.order_by(
        TelegramMessage.created_at.desc()
    ).limit(5).all()
    return render_template("dashboard.html", stats=stats, recent_messages=recent_messages)


# ─── Documents ───────────────────────────────────────────────────────────────

@app.route("/documents")
@login_required
def documents():
    docs = Document.query.order_by(Document.uploaded_at.desc()).all()
    return render_template("documents.html", documents=docs)


@app.route("/documents/upload", methods=["POST"])
@login_required
def upload_document():
    if "file" not in request.files:
        flash("Файл не выбран.", "danger")
        return redirect(url_for("documents"))

    file = request.files["file"]
    if not file or file.filename == "":
        flash("Файл не выбран.", "danger")
        return redirect(url_for("documents"))

    if not allowed_file(file.filename):
        flash("Неподдерживаемый формат файла.", "danger")
        return redirect(url_for("documents"))

    original_name = file.filename
    ext = original_name.rsplit(".", 1)[1].lower()
    unique_name = f"{uuid.uuid4().hex}.{ext}"
    filepath = os.path.join(app.config["UPLOAD_FOLDER"], unique_name)
    file.save(filepath)
    file_size = os.path.getsize(filepath)

    doc = Document(
        filename=unique_name,
        original_name=original_name,
        file_type=ext,
        file_size=file_size,
        description=request.form.get("description", ""),
        category=request.form.get("category", ""),
        uploaded_by=current_user.username,
    )
    db.session.add(doc)
    db.session.commit()

    flash(f'Документ «{original_name}» загружен. Нажмите «Индексировать» для добавления в базу знаний.', "success")
    return redirect(url_for("documents"))


@app.route("/documents/<int:doc_id>/index", methods=["POST"])
@login_required
def index_document(doc_id):
    doc = Document.query.get_or_404(doc_id)
    filepath = os.path.join(app.config["UPLOAD_FOLDER"], doc.filename)

    if not os.path.exists(filepath):
        flash("Файл не найден на диске.", "danger")
        return redirect(url_for("documents"))

    from utils.document_processor import process_document
    from utils.vector_store import add_chunks, delete_document_chunks

    chunk_size = int(AppSetting.get("CHUNK_SIZE") or app.config["CHUNK_SIZE"])
    chunk_overlap = int(AppSetting.get("CHUNK_OVERLAP") or app.config["CHUNK_OVERLAP"])
    embed_model = AppSetting.get("EMBED_MODEL") or app.config["EMBED_MODEL"]

    # Re-index: remove old chunks first
    if doc.is_indexed:
        delete_document_chunks(str(doc.id), app.config["CHROMA_PATH"])

    chunks = process_document(
        filepath, doc.file_type,
        {"id": doc.id, "original_name": doc.original_name, "category": doc.category},
        chunk_size=chunk_size,
        overlap=chunk_overlap,
    )

    if not chunks:
        flash("Не удалось извлечь текст из документа.", "danger")
        return redirect(url_for("documents"))

    add_chunks(chunks, app.config["CHROMA_PATH"], embed_model=embed_model)

    doc.is_indexed = True
    doc.chunks_count = len(chunks)
    doc.indexed_at = datetime.utcnow()
    db.session.commit()

    flash(f'Документ «{doc.original_name}» проиндексирован ({len(chunks)} фрагментов).', "success")
    return redirect(url_for("documents"))


@app.route("/documents/<int:doc_id>/delete", methods=["POST"])
@login_required
def delete_document(doc_id):
    doc = Document.query.get_or_404(doc_id)

    if doc.is_indexed:
        from utils.vector_store import delete_document_chunks
        delete_document_chunks(str(doc.id), app.config["CHROMA_PATH"])

    filepath = os.path.join(app.config["UPLOAD_FOLDER"], doc.filename)
    if os.path.exists(filepath):
        os.remove(filepath)

    db.session.delete(doc)
    db.session.commit()
    flash(f'Документ «{doc.original_name}» удалён.', "success")
    return redirect(url_for("documents"))


# ─── Chat (Web) ───────────────────────────────────────────────────────────────

@app.route("/chat")
@login_required
def chat():
    if "chat_session_id" not in session:
        session["chat_session_id"] = uuid.uuid4().hex
    history = ChatHistory.query.filter_by(
        session_id=session["chat_session_id"]
    ).order_by(ChatHistory.created_at).all()
    return render_template("chat.html", history=history)


@app.route("/chat/ask", methods=["POST"])
@login_required
def chat_ask():
    question = request.json.get("question", "").strip()
    if not question:
        return jsonify({"error": "Пустой вопрос"}), 400

    session_id = session.get("chat_session_id", uuid.uuid4().hex)
    session["chat_session_id"] = session_id

    history_rows = ChatHistory.query.filter_by(session_id=session_id).order_by(
        ChatHistory.created_at
    ).all()
    chat_history = [{"role": r.role, "content": r.content} for r in history_rows]

    from utils.agent import ask_agent
    api_key = AppSetting.get("ANTHROPIC_API_KEY") or app.config["ANTHROPIC_API_KEY"]
    claude_model = AppSetting.get("CLAUDE_MODEL") or app.config["CLAUDE_MODEL"]
    embed_model = AppSetting.get("EMBED_MODEL") or app.config["EMBED_MODEL"]
    top_k = int(AppSetting.get("TOP_K_RESULTS") or app.config["TOP_K_RESULTS"])

    result = ask_agent(
        question=question,
        chroma_path=app.config["CHROMA_PATH"],
        anthropic_api_key=api_key,
        claude_model=claude_model,
        embed_model=embed_model,
        top_k=top_k,
        chat_history=chat_history,
    )

    # Save to history
    db.session.add(ChatHistory(session_id=session_id, role="user", content=question))
    db.session.add(ChatHistory(
        session_id=session_id, role="assistant",
        content=result["answer"],
        sources=json.dumps(result["sources"], ensure_ascii=False),
    ))
    db.session.commit()

    return jsonify(result)


@app.route("/chat/clear", methods=["POST"])
@login_required
def chat_clear():
    session_id = session.get("chat_session_id")
    if session_id:
        ChatHistory.query.filter_by(session_id=session_id).delete()
        db.session.commit()
    session.pop("chat_session_id", None)
    return jsonify({"ok": True})


# ─── Telegram Users ───────────────────────────────────────────────────────────

@app.route("/telegram/users")
@login_required
def telegram_users():
    users = TelegramUser.query.order_by(TelegramUser.created_at.desc()).all()
    return render_template("telegram_users.html", users=users)


@app.route("/telegram/users/add", methods=["POST"])
@login_required
def telegram_user_add():
    telegram_id = request.form.get("telegram_id", "").strip()
    username = request.form.get("username", "").strip()
    full_name = request.form.get("full_name", "").strip()
    note = request.form.get("note", "").strip()

    if not telegram_id or not telegram_id.isdigit():
        flash("Telegram ID должен быть числом.", "danger")
        return redirect(url_for("telegram_users"))

    existing = TelegramUser.query.filter_by(telegram_id=int(telegram_id)).first()
    if existing:
        flash("Пользователь с таким Telegram ID уже существует.", "warning")
        return redirect(url_for("telegram_users"))

    user = TelegramUser(
        telegram_id=int(telegram_id),
        username=username or None,
        full_name=full_name or None,
        note=note or None,
        added_by=current_user.username,
    )
    db.session.add(user)
    db.session.commit()
    flash(f"Пользователь {full_name or telegram_id} добавлен.", "success")
    return redirect(url_for("telegram_users"))


@app.route("/telegram/users/<int:user_id>/toggle", methods=["POST"])
@login_required
def telegram_user_toggle(user_id):
    user = TelegramUser.query.get_or_404(user_id)
    user.is_active = not user.is_active
    db.session.commit()
    status = "активирован" if user.is_active else "деактивирован"
    flash(f"Пользователь {user.full_name or user.telegram_id} {status}.", "success")
    return redirect(url_for("telegram_users"))


@app.route("/telegram/users/<int:user_id>/delete", methods=["POST"])
@login_required
def telegram_user_delete(user_id):
    user = TelegramUser.query.get_or_404(user_id)
    db.session.delete(user)
    db.session.commit()
    flash("Пользователь удалён.", "success")
    return redirect(url_for("telegram_users"))


# ─── Telegram Messages Log ────────────────────────────────────────────────────

@app.route("/telegram/messages")
@login_required
def telegram_messages():
    page = request.args.get("page", 1, type=int)
    messages = TelegramMessage.query.order_by(
        TelegramMessage.created_at.desc()
    ).paginate(page=page, per_page=20)
    return render_template("telegram_messages.html", messages=messages)


# ─── Settings ─────────────────────────────────────────────────────────────────

@app.route("/settings", methods=["GET", "POST"])
@login_required
def settings():
    if request.method == "POST":
        keys = [
            "ANTHROPIC_API_KEY", "TELEGRAM_BOT_TOKEN", "CLAUDE_MODEL",
            "EMBED_MODEL", "CHUNK_SIZE", "CHUNK_OVERLAP", "TOP_K_RESULTS",
        ]
        descriptions = {
            "ANTHROPIC_API_KEY": "API-ключ Anthropic Claude",
            "TELEGRAM_BOT_TOKEN": "Токен Telegram-бота",
            "CLAUDE_MODEL": "Модель Claude",
            "EMBED_MODEL": "Модель эмбеддингов",
            "CHUNK_SIZE": "Размер фрагмента (слов)",
            "CHUNK_OVERLAP": "Перекрытие фрагментов (слов)",
            "TOP_K_RESULTS": "Количество найденных фрагментов",
        }
        for key in keys:
            val = request.form.get(key, "").strip()
            AppSetting.set(key, val, descriptions.get(key))

        flash("Настройки сохранены.", "success")
        return redirect(url_for("settings"))

    current_settings = {
        "ANTHROPIC_API_KEY": AppSetting.get("ANTHROPIC_API_KEY") or app.config["ANTHROPIC_API_KEY"],
        "TELEGRAM_BOT_TOKEN": AppSetting.get("TELEGRAM_BOT_TOKEN") or app.config["TELEGRAM_BOT_TOKEN"],
        "CLAUDE_MODEL": AppSetting.get("CLAUDE_MODEL") or app.config["CLAUDE_MODEL"],
        "EMBED_MODEL": AppSetting.get("EMBED_MODEL") or app.config["EMBED_MODEL"],
        "CHUNK_SIZE": AppSetting.get("CHUNK_SIZE") or str(app.config["CHUNK_SIZE"]),
        "CHUNK_OVERLAP": AppSetting.get("CHUNK_OVERLAP") or str(app.config["CHUNK_OVERLAP"]),
        "TOP_K_RESULTS": AppSetting.get("TOP_K_RESULTS") or str(app.config["TOP_K_RESULTS"]),
    }
    return render_template("settings.html", settings=current_settings)


# ─── Admin Users ──────────────────────────────────────────────────────────────

@app.route("/admins")
@login_required
def admins():
    if not current_user.is_superadmin:
        abort(403)
    users = AdminUser.query.order_by(AdminUser.created_at).all()
    return render_template("admins.html", users=users)


@app.route("/admins/add", methods=["POST"])
@login_required
def admin_add():
    if not current_user.is_superadmin:
        abort(403)
    username = request.form.get("username", "").strip()
    email = request.form.get("email", "").strip()
    password = request.form.get("password", "")
    is_superadmin = bool(request.form.get("is_superadmin"))

    if not username or not email or not password:
        flash("Заполните все поля.", "danger")
        return redirect(url_for("admins"))

    if AdminUser.query.filter_by(username=username).first():
        flash("Пользователь с таким именем уже существует.", "warning")
        return redirect(url_for("admins"))

    user = AdminUser(username=username, email=email, is_superadmin=is_superadmin)
    user.set_password(password)
    db.session.add(user)
    db.session.commit()
    flash(f"Администратор {username} создан.", "success")
    return redirect(url_for("admins"))


@app.route("/admins/<int:user_id>/delete", methods=["POST"])
@login_required
def admin_delete(user_id):
    if not current_user.is_superadmin:
        abort(403)
    if user_id == current_user.id:
        flash("Нельзя удалить самого себя.", "warning")
        return redirect(url_for("admins"))
    user = AdminUser.query.get_or_404(user_id)
    db.session.delete(user)
    db.session.commit()
    flash(f"Администратор {user.username} удалён.", "success")
    return redirect(url_for("admins"))


# ─── Bot Status API ───────────────────────────────────────────────────────────

@app.route("/api/bot/status")
@login_required
def bot_status():
    token = AppSetting.get("TELEGRAM_BOT_TOKEN") or app.config["TELEGRAM_BOT_TOKEN"]
    return jsonify({"running": bool(token), "token_set": bool(token)})


# ─── Init DB ──────────────────────────────────────────────────────────────────

def init_db():
    os.makedirs(os.path.dirname(app.config["SQLALCHEMY_DATABASE_URI"].split("///")[1]), exist_ok=True)
    with app.app_context():
        db.create_all()
        if not AdminUser.query.first():
            admin = AdminUser(username="admin", email="admin@example.com", is_superadmin=True)
            admin.set_password("admin")
            db.session.add(admin)
            db.session.commit()
            logger.info("Created default admin: admin / admin")


if __name__ == "__main__":
    init_db()
    app.run(debug=True, host="0.0.0.0", port=5000)
