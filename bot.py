"""
Telegram bot for Путеводитель.
Run separately: python bot.py
"""
import os
import sys
import logging
import asyncio
from datetime import datetime

from telegram import Update, BotCommand
from telegram.ext import (
    Application, CommandHandler, MessageHandler,
    ContextTypes, filters,
)
from telegram.constants import ChatAction

# Add project root to path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from config import Config
from models import db, TelegramUser, TelegramMessage, AppSetting
from utils.agent import ask_agent

# We need Flask app context for DB access
from app import app as flask_app, init_db

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)


def is_user_allowed(telegram_id: int) -> TelegramUser | None:
    with flask_app.app_context():
        user = TelegramUser.query.filter_by(
            telegram_id=telegram_id, is_active=True
        ).first()
        return user


def update_user_stats(telegram_id: int, username: str = None):
    with flask_app.app_context():
        user = TelegramUser.query.filter_by(telegram_id=telegram_id).first()
        if user:
            user.last_activity = datetime.utcnow()
            user.messages_count = (user.messages_count or 0) + 1
            if username and not user.username:
                user.username = username
            db.session.commit()


def save_message(telegram_id: int, username: str, question: str, answer: str, sources: list, answered: bool):
    with flask_app.app_context():
        import json
        msg = TelegramMessage(
            telegram_user_id=telegram_id,
            username=username,
            question=question,
            answer=answer,
            sources=json.dumps(sources, ensure_ascii=False),
            answered=answered,
        )
        db.session.add(msg)
        db.session.commit()


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    telegram_id = update.effective_user.id
    user = is_user_allowed(telegram_id)

    if not user:
        await update.message.reply_text(
            "⛔ У вас нет доступа к этому боту.\n\n"
            "Для получения доступа обратитесь к администратору."
        )
        return

    name = user.full_name or update.effective_user.first_name or "Коллега"
    await update.message.reply_text(
        f"👋 Добро пожаловать, {name}!\n\n"
        "Я — «Путеводитель», ваш помощник по регламентам и документам организации.\n\n"
        "Задайте вопрос по документам, и я постараюсь найти ответ.\n\n"
        "📌 Команды:\n"
        "/start — это сообщение\n"
        "/help — помощь\n"
        "/clear — очистить историю диалога"
    )


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    telegram_id = update.effective_user.id
    if not is_user_allowed(telegram_id):
        await update.message.reply_text("⛔ У вас нет доступа.")
        return

    await update.message.reply_text(
        "ℹ️ *Как пользоваться ботом:*\n\n"
        "Просто напишите вопрос — я найду ответ в документах организации.\n\n"
        "Если информации нет в документах — честно скажу об этом.\n\n"
        "*/clear* — начать новый диалог (очистить контекст)\n"
        "*/start* — приветственное сообщение",
        parse_mode="Markdown"
    )


async def clear_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    telegram_id = update.effective_user.id
    if not is_user_allowed(telegram_id):
        await update.message.reply_text("⛔ У вас нет доступа.")
        return

    context.user_data.clear()
    await update.message.reply_text("🗑️ История диалога очищена. Начнём сначала!")


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    telegram_id = update.effective_user.id
    username = update.effective_user.username
    question = update.message.text.strip()

    user = is_user_allowed(telegram_id)
    if not user:
        await update.message.reply_text(
            "⛔ У вас нет доступа к боту.\n"
            "Обратитесь к администратору."
        )
        return

    if not question:
        return

    await update.message.chat.send_action(ChatAction.TYPING)

    # Get chat history from user_data
    chat_history = context.user_data.get("history", [])

    with flask_app.app_context():
        api_key = AppSetting.get("ANTHROPIC_API_KEY") or Config.ANTHROPIC_API_KEY
        claude_model = AppSetting.get("CLAUDE_MODEL") or Config.CLAUDE_MODEL
        embed_model = AppSetting.get("EMBED_MODEL") or Config.EMBED_MODEL
        top_k = int(AppSetting.get("TOP_K_RESULTS") or Config.TOP_K_RESULTS)

    result = ask_agent(
        question=question,
        chroma_path=Config.CHROMA_PATH,
        anthropic_api_key=api_key,
        claude_model=claude_model,
        embed_model=embed_model,
        top_k=top_k,
        chat_history=chat_history,
    )

    answer = result["answer"]
    sources = result.get("sources", [])

    # Format response
    response_text = answer
    if sources:
        sources_text = "\n".join(f"• {s}" for s in sources)
        response_text += f"\n\n📄 *Источники:*\n{sources_text}"

    # Save to history (keep last 6 messages)
    chat_history.append({"role": "user", "content": question})
    chat_history.append({"role": "assistant", "content": answer})
    context.user_data["history"] = chat_history[-12:]

    update_user_stats(telegram_id, username)
    save_message(telegram_id, username or "", question, answer, sources, result.get("found", False))

    # Telegram has 4096 char limit
    if len(response_text) > 4000:
        response_text = response_text[:3990] + "…"

    await update.message.reply_text(response_text, parse_mode="Markdown")


async def unknown_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    telegram_id = update.effective_user.id
    if not is_user_allowed(telegram_id):
        await update.message.reply_text("⛔ У вас нет доступа.")
        return
    await update.message.reply_text("Пожалуйста, отправьте текстовый вопрос.")


def get_token() -> str:
    with flask_app.app_context():
        token = AppSetting.get("TELEGRAM_BOT_TOKEN") or Config.TELEGRAM_BOT_TOKEN
    if not token:
        raise ValueError(
            "Токен Telegram-бота не настроен. "
            "Установите TELEGRAM_BOT_TOKEN в настройках или .env файле."
        )
    return token


def run_bot():
    init_db()
    token = get_token()
    logger.info("Starting Путеводитель Telegram bot...")

    application = Application.builder().token(token).build()

    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("help", help_command))
    application.add_handler(CommandHandler("clear", clear_command))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    application.add_handler(MessageHandler(~filters.TEXT, unknown_message))

    logger.info("Bot is running. Press Ctrl+C to stop.")
    application.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    run_bot()
