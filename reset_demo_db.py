"""Создаёт чистую демонстрационную базу demo/documents.db."""

import os

import database

DEMO_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "demo")
DEMO_DB = os.path.join(DEMO_DIR, "documents.db")


def main() -> None:
    os.makedirs(DEMO_DIR, exist_ok=True)
    if os.path.exists(DEMO_DB):
        os.remove(DEMO_DB)

    database.DB_NAME = DEMO_DB
    database.create_table()
    database.insert_sample_documents()

    print(f"Демонстрационная база: {DEMO_DB}")
    print(f"Записей: {len(database.get_all_documents())}")


if __name__ == "__main__":
    main()
