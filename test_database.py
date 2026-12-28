"""Проверка операций с базой данных на временной копии.

Скрипт никогда не открывает рабочую documents.db: на время выполнения
database.DB_NAME перенаправляется во временный каталог. Импорт модуля
не выполняет никаких операций — запуск только через ``python test_database.py``.
"""

import os
import tempfile

import database


def main() -> None:
    original_db_name = database.DB_NAME
    with tempfile.TemporaryDirectory() as temp_dir:
        database.DB_NAME = os.path.join(temp_dir, "test_documents.db")
        try:
            database.initialize_database()

            # 1. Получаем все документы
            print("Все документы:")
            for document in database.get_all_documents():
                print(document)

            # 2. Добавляем новый документ
            new_id = database.add_document(
                "Тестовый документ",
                "Тест",
                "2026-12-11",
                "Проверка добавления записи",
                "Новый",
            )
            print("\nДобавлен документ с ID:", new_id)
            assert new_id is not None

            # 3. Ищем документ
            print("\nРезультат поиска:")
            found = database.search_documents("Тестовый")
            print(found)
            assert any(row[0] == new_id for row in found)

            # 4. Изменяем документ
            result = database.update_document(
                new_id,
                "Обновлённый документ",
                "Тест",
                "2026-12-11",
                "Проверка изменения записи",
                "Проверен",
            )
            print("\nИзменение выполнено:", result)
            assert result

            # 5. Удаляем документ
            result = database.delete_document(new_id)
            print("Удаление выполнено:", result)
            assert result

            # 6. Проверяем, что в базе остались исходные три записи
            print("\nДокументы после тестирования:")
            rows = database.get_all_documents()
            for document in rows:
                print(document)
            assert len(rows) == 3
        finally:
            database.DB_NAME = original_db_name


if __name__ == "__main__":
    main()
