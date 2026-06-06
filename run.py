"""
Entry point для запуска Flask-приложения.
Использование: python run.py
"""
from app import app, init_db

if __name__ == "__main__":
    init_db()
    print("=" * 50)
    print("  Путеводитель — AI-ассистент по документам")
    print("=" * 50)
    print("  Веб-интерфейс: http://localhost:5000")
    print("  Логин: admin  |  Пароль: admin")
    print("  (смените пароль после первого входа!)")
    print("=" * 50)
    app.run(debug=False, host="0.0.0.0", port=5000)
