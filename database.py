"""Работа с базой данных SQLite для системы учёта документов."""

import sqlite3
from contextlib import contextmanager
from pathlib import Path

# Абсолютный путь: база всегда создаётся рядом с этим скриптом,
# независимо от текущей рабочей директории процесса.
DB_NAME = str(Path(__file__).resolve().parent / "documents.db")

# Структура таблицы документов.
# Поля соответствуют модели Document из main.py.
CREATE_TABLE_QUERY = """
CREATE TABLE IF NOT EXISTS documents (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,  -- уникальный номер
    title       TEXT NOT NULL,                      -- название документа
    category    TEXT NOT NULL,                      -- категория / тип
    date        TEXT NOT NULL,                      -- дата регистрации (ГГГГ-ММ-ДД)
    description TEXT,                               -- краткая информация
    status      TEXT NOT NULL                       -- текущая обработка
);
"""

# Вымышленные данные для начального заполнения базы.
SAMPLE_DOCUMENTS = [
    ("Договор №42-А", "Договор", "2026-01-15",
     "Договор на поставку вымышленного оборудования", "Новый"),
    ("Счёт-фактура №7", "Счёт", "2026-02-03",
     "Оплата услуг вымышленной компании", "В работе"),
    ("Отчёт за март", "Отчёт", "2026-03-28",
     "Сводный отчёт по вымышленным операциям", "Проверен"),
]


@contextmanager
def get_connection():
    """Открывает соединение, управляет транзакцией и закрывает его."""
    connection = sqlite3.connect(DB_NAME)
    # Нужен для каскадного удаления метаданных вложений вместе с документом.
    connection.execute("PRAGMA foreign_keys = ON")
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def create_table() -> None:
    """Создаёт таблицу documents, если её ещё нет."""
    with get_connection() as connection:
        connection.execute(CREATE_TABLE_QUERY)


def insert_sample_documents() -> None:
    """Добавляет тестовые документы, если таблица пуста."""
    with get_connection() as connection:
        count = connection.execute(
            "SELECT COUNT(*) FROM documents"
        ).fetchone()[0]
        if count == 0:
            connection.executemany(
                """
                INSERT INTO documents
                (title, category, date, description, status)
                VALUES (?, ?, ?, ?, ?)
                """,
                SAMPLE_DOCUMENTS
            )


def add_document(title, category, date, description, status):
    """Добавляет новый документ в базу данных."""
    with get_connection() as connection:
        cursor = connection.execute(
            """
            INSERT INTO documents
            (title, category, date, description, status)
            VALUES (?, ?, ?, ?, ?)
            """,
            (title, category, date, description, status)
        )
        return cursor.lastrowid


def get_all_documents():
    """Возвращает все документы из базы данных."""
    with get_connection() as connection:
        cursor = connection.execute(
            "SELECT * FROM documents ORDER BY id"
        )
        return cursor.fetchall()


def search_documents(keyword):
    """Ищет документы по названию, категории и описанию.

    Символы `%`, `_` и `\\` экранируются, чтобы восприниматься как
    обычный текст, а не как подстановочные знаки SQL LIKE.
    """
    keyword = keyword.strip()
    if not keyword:
        return []
    escaped = (keyword.replace("\\", "\\\\")
                      .replace("%", "\\%")
                      .replace("_", "\\_"))
    pattern = f"%{escaped}%"
    with get_connection() as connection:
        cursor = connection.execute(
            """
            SELECT * FROM documents
            WHERE title LIKE ? ESCAPE '\\'
               OR category LIKE ? ESCAPE '\\'
               OR description LIKE ? ESCAPE '\\'
            """,
            (pattern, pattern, pattern)
        )
        return cursor.fetchall()


def update_document(document_id, title, category, date,
                    description, status):
    """Изменяет информацию о документе."""
    with get_connection() as connection:
        cursor = connection.execute(
            """
            UPDATE documents
            SET title = ?,
                category = ?,
                date = ?,
                description = ?,
                status = ?
            WHERE id = ?
            """,
            (title, category, date, description,
             status, document_id)
        )
        return cursor.rowcount > 0


def delete_document(document_id):
    """Удаляет документ по его ID."""
    with get_connection() as connection:
        cursor = connection.execute(
            "DELETE FROM documents WHERE id = ?",
            (document_id,)
        )
        return cursor.rowcount > 0


def initialize_database() -> None:
    """Готовит базу: создаёт таблицу и заполняет её только один раз.

    Если таблица уже существует (даже пустая), тестовые записи не
    добавляются повторно — удалённые пользователем документы остаются
    удалёнными и после перезапуска приложения.
    """
    with get_connection() as connection:
        exists = connection.execute(
            "SELECT 1 FROM sqlite_master "
            "WHERE type = 'table' AND name = 'documents'"
        ).fetchone()
    if not exists:
        create_table()
        insert_sample_documents()


if __name__ == "__main__":
    initialize_database()
    print(f"База данных '{DB_NAME}' готова к работе.")
