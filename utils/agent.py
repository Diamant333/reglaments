import json
import logging
from typing import List, Dict, Tuple, Optional

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """Ты — корпоративный помощник «Путеводитель». Твоя единственная задача — отвечать на вопросы сотрудников, опираясь ТОЛЬКО на предоставленные фрагменты документов организации.

СТРОГИЕ ПРАВИЛА:
1. Отвечай ТОЛЬКО на основе информации из предоставленных фрагментов документов.
2. Если информация по вопросу отсутствует или недостаточна в документах — честно сообщи об этом. Например: «В доступных документах я не нашёл информации по данному вопросу. Рекомендую обратиться к ответственному сотруднику или руководителю.»
3. НЕ ПРИДУМЫВАЙ и не дополняй информацию из своих знаний, если она не подтверждена документами.
4. При ответе ссылайся на конкретные документы (их названия указаны в метаданных фрагментов).
5. Отвечай на русском языке, чётко и структурированно.
6. Если вопрос не касается документов организации — вежливо объясни, что ты специализируешься только на регламентах и документах компании.
"""


def build_context(hits: List[Dict]) -> Tuple[str, List[str]]:
    """Format search results into context string and source list."""
    if not hits:
        return "", []

    context_parts = []
    sources = set()

    for i, hit in enumerate(hits, 1):
        doc_name = hit["metadata"].get("doc_name", "Неизвестный документ")
        category = hit["metadata"].get("category", "")
        score = hit.get("score", 0)

        header = f"[Фрагмент {i} | Документ: {doc_name}"
        if category:
            header += f" | Категория: {category}"
        header += f" | Релевантность: {score:.2f}]"

        context_parts.append(f"{header}\n{hit['text']}")
        sources.add(doc_name)

    context = "\n\n---\n\n".join(context_parts)
    return context, list(sources)


def ask_agent(
    question: str,
    chroma_path: str,
    anthropic_api_key: str,
    claude_model: str = "claude-sonnet-4-6",
    embed_model: str = "all-MiniLM-L6-v2",
    top_k: int = 5,
    chat_history: Optional[List[Dict]] = None,
) -> Dict:
    """
    Main entry point. Returns dict with 'answer', 'sources', 'found'.
    """
    from utils.vector_store import search

    if not anthropic_api_key:
        return {
            "answer": "Ошибка: API-ключ Anthropic не настроен. Обратитесь к администратору.",
            "sources": [],
            "found": False,
        }

    hits = search(question, chroma_path, embed_model=embed_model, top_k=top_k)

    # Filter by minimum relevance threshold
    hits = [h for h in hits if h.get("score", 0) >= 0.25]

    context, sources = build_context(hits)

    if not context:
        return {
            "answer": (
                "В загруженных документах я не нашёл информации по вашему вопросу.\n\n"
                "Если вопрос связан с регламентами организации — возможно, нужный документ ещё не загружен. "
                "Рекомендую обратиться к ответственному сотруднику или руководителю."
            ),
            "sources": [],
            "found": False,
        }

    user_message = (
        f"Вопрос пользователя: {question}\n\n"
        f"Фрагменты из документов для ответа:\n\n{context}"
    )

    messages = []
    if chat_history:
        for msg in chat_history[-6:]:  # last 3 turns
            messages.append({"role": msg["role"], "content": msg["content"]})
    messages.append({"role": "user", "content": user_message})

    try:
        import anthropic
        client = anthropic.Anthropic(api_key=anthropic_api_key)
        response = client.messages.create(
            model=claude_model,
            max_tokens=1500,
            system=SYSTEM_PROMPT,
            messages=messages,
        )
        answer = response.content[0].text
    except Exception as e:
        logger.error(f"Anthropic API error: {e}")
        answer = f"Произошла ошибка при обращении к языковой модели: {str(e)}"
        return {"answer": answer, "sources": [], "found": False}

    return {
        "answer": answer,
        "sources": sources,
        "found": True,
    }
