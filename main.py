"""DocumentManager — система учёта документов.

Точка входа: по умолчанию запускается GUI, консольный режим — --console.
Оба интерфейса используют один и тот же модуль database.
"""

import getpass
import sys
from dataclasses import dataclass
from typing import Any, Optional, Sequence

import database
from data_source import ApiDataSource, LocalDataSource
from utils import is_non_empty, is_valid_date, parse_id, shorten

# Активный источник данных; по умолчанию локальный (используется тестами
# и при запуске с --local).
ACTIVE_SOURCE = None


def get_source():
    """Возвращает активный источник данных."""
    if ACTIVE_SOURCE is None:
        return LocalDataSource()
    return ACTIVE_SOURCE


def current_role() -> str:
    """Роль активного пользователя (для ограничений в консоли)."""
    try:
        return get_source().current_user().get("role", "viewer")
    except Exception:  # noqa: BLE001 — при истёкшей сессии прав на запись нет
        return "viewer"


def build_source():
    """Создаёт источник по аргументам запуска."""
    if "--local" in sys.argv:
        return LocalDataSource()
    url = "http://127.0.0.1:8000"
    if "--api-url" in sys.argv:
        index = sys.argv.index("--api-url")
        if index + 1 < len(sys.argv):
            url = sys.argv[index + 1]
    return ApiDataSource(url)


@dataclass
class Document:
    """Одна запись-документ (все данные вымышленные)."""

    id: Optional[int]   # уникальный номер
    title: str          # название документа
    category: str       # категория / тип документа
    date: str           # дата регистрации в формате ГГГГ-ММ-ДД
    description: str    # краткая информация
    status: str         # текущая обработка


# ---------------------------------------------------------------------------
# Проверка ввода
# ---------------------------------------------------------------------------

def prompt_value(prompt: str, *, allow_empty: bool = False,
                 is_date: bool = False) -> Optional[str]:
    """Запрашивает значение, проверяя пустоту и формат даты.

    Возвращает None, если пользователь решил отменить операцию.
    """
    while True:
        value = input(prompt).strip()
        if value.lower() in {"0", "отмена", "cancel"}:
            print("Операция отменена.")
            return None
        if not value:
            if allow_empty:
                return ""
            print("Поле не может быть пустым. Введите '0' для отмены.")
            continue
        if is_date and not is_valid_date(value):
            print("Неверная дата. Нужен формат ГГГГ-ММ-ДД, например 2026-12-11.")
            continue
        return value


def prompt_id() -> Optional[int]:
    """Запрашивает ID документа до корректного ввода или отмены."""
    while True:
        value = input("Введите ID документа (0 — отмена): ").strip()
        if value.lower() in {"0", "отмена", "cancel"}:
            print("Операция отменена.")
            return None
        document_id = parse_id(value)
        if document_id is None:
            print("ID должен быть положительным целым числом.")
            continue
        return document_id


# ---------------------------------------------------------------------------
# Отображение
# ---------------------------------------------------------------------------

WIDTHS = (4, 26, 14, 12, 32, 12)
HEADERS = ("ID", "Название", "Категория", "Дата", "Описание", "Статус")


def format_row(values: Sequence[Any]) -> str:
    """Форматирует одну строку таблицы."""
    return " | ".join(
        shorten(value, width).ljust(width)
        for value, width in zip(values, WIDTHS)
    )


def print_documents(rows: Sequence[Sequence[Any]]) -> None:
    """Выводит документы в виде таблицы."""
    if not rows:
        print("Записей не найдено.")
        return
    print(format_row(HEADERS))
    print("-+-".join("-" * width for width in WIDTHS))
    for row in rows:
        document = Document(*row)
        print(format_row((document.id, document.title, document.category,
                          document.date, document.description, document.status)))


def find_document(document_id: int) -> Optional[Sequence[Any]]:
    """Ищет документ по ID среди всех записей базы."""
    for row in get_source().get_all_documents():
        if row[0] == document_id:
            return row
    return None


# ---------------------------------------------------------------------------
# Операции меню
# ---------------------------------------------------------------------------

def show_all() -> None:
    """Показывает все документы."""
    print("\n--- Все документы ---")
    print_documents(get_source().get_all_documents())


def add_new_document() -> None:
    """Добавляет новый документ по введённым данным."""
    print("\n--- Добавление документа ---")
    print("Для отмены введите '0' на любом шаге.")

    title = prompt_value("Название: ")
    if title is None:
        return
    category = prompt_value("Категория: ")
    if category is None:
        return
    document_date = prompt_value("Дата регистрации (ГГГГ-ММ-ДД): ", is_date=True)
    if document_date is None:
        return
    description = prompt_value("Описание (можно оставить пустым): ",
                               allow_empty=True)
    if description is None:
        return
    status = prompt_value("Статус: ")
    if status is None:
        return

    document_id = get_source().add_document(
        title, category, document_date, description, status
    )
    print(f"Документ добавлен с ID {document_id}.")


def search_documents() -> None:
    """Ищет документы по ключевому слову."""
    print("\n--- Поиск документов ---")
    keyword = input("Ключевое слово для поиска: ").strip()
    if not is_non_empty(keyword):
        print("Ключевое слово не может быть пустым.")
        return
    results = get_source().search_documents(keyword)
    print(f"Найдено документов: {len(results)}")
    print_documents(results)


def edit_document() -> None:
    """Изменяет существующий документ по ID."""
    print("\n--- Редактирование документа ---")
    document_id = prompt_id()
    if document_id is None:
        return
    current = find_document(document_id)
    if current is None:
        print(f"Документ с ID {document_id} не найден.")
        return

    print("Текущие значения:")
    print_documents([current])
    print("Оставьте поле пустым, чтобы сохранить текущее значение.")

    _, old_title, old_category, old_date, old_description, old_status = current

    title = prompt_value("Новое название: ", allow_empty=True)
    if title is None:
        return
    category = prompt_value("Новая категория: ", allow_empty=True)
    if category is None:
        return
    document_date = prompt_value(
        "Новая дата (ГГГГ-ММ-ДД): ", allow_empty=True, is_date=True
    )
    if document_date is None:
        return
    description = prompt_value("Новое описание: ", allow_empty=True)
    if description is None:
        return
    status = prompt_value("Новый статус: ", allow_empty=True)
    if status is None:
        return

    # Пустое поле означает «оставить без изменений», отмена уже обработана.
    title = title or old_title
    category = category or old_category
    document_date = document_date or old_date
    description = description or old_description
    status = status or old_status

    changed = get_source().update_document(
        document_id, title, category, document_date, description, status
    )
    if changed:
        print("Документ успешно изменён.")
    else:
        print("Не удалось изменить документ.")


def delete_document() -> None:
    """Удаляет документ по ID после подтверждения."""
    print("\n--- Удаление документа ---")
    document_id = prompt_id()
    if document_id is None:
        return
    current = find_document(document_id)
    if current is None:
        print(f"Документ с ID {document_id} не найден.")
        return

    print_documents([current])
    while True:
        answer = input("Удалить документ? (да/нет): ").strip().lower()
        if answer in {"да", "д", "y", "yes"}:
            if get_source().delete_document(document_id):
                print("Документ удалён.")
            else:
                print("Не удалось удалить документ.")
            return
        if answer in {"нет", "н", "n", "no", ""}:
            print("Удаление отменено.")
            return
        print("Ответьте 'да' или 'нет'.")


def show_menu() -> None:
    """Выводит главное меню программы."""
    print("\n=== Система учёта документов ===")
    print("1. Добавить документ")
    print("2. Найти / отфильтровать документы")
    print("3. Редактировать документ")
    print("4. Удалить документ")
    print("5. Показать все документы")
    print("0. Выход")


ACTIONS = {
    "1": add_new_document,
    "2": search_documents,
    "3": edit_document,
    "4": delete_document,
    "5": show_all,
}


def run_console(source=None) -> None:
    """Подготавливает источник данных и запускает консольное меню."""
    global ACTIVE_SOURCE
    ACTIVE_SOURCE = source or build_source()
    ACTIVE_SOURCE.initialize()
    if isinstance(ACTIVE_SOURCE, ApiDataSource):
        print("Вход в DocumentManager.")
        for _ in range(3):
            username = input("Логин: ").strip()
            password = getpass.getpass("Пароль: ")
            try:
                user = ACTIVE_SOURCE.login(username, password)
                break
            except Exception as exc:  # noqa: BLE001
                print(f"Ошибка входа: {exc}")
        else:
            print("Слишком много неудачных попыток. Выход.")
            return
        print(f"Вы вошли как {user['username']} ({user['role']}).")

    print("DocumentManager — система учёта документов (вымышленные данные).")

    while True:
        show_menu()
        try:
            choice = input("Выберите действие: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nВыход из программы.")
            break

        if choice == "0":
            if isinstance(ACTIVE_SOURCE, ApiDataSource):
                try:
                    ACTIVE_SOURCE.logout()
                except Exception:  # noqa: BLE001
                    pass
            print("Выход из программы.")
            break
        action = ACTIONS.get(choice)
        if action is None:
            print("Неизвестный пункт меню. Попробуйте ещё раз.")
            continue
        if choice in {"1", "3", "4"} and current_role() not in {"admin", "editor"}:
            print("Недостаточно прав для этой операции.")
            continue
        try:
            action()
        except (EOFError, KeyboardInterrupt):
            print("\nОперация прервана.")
        except Exception as exc:  # noqa: BLE001 — продолжить работу меню
            print(f"Ошибка: {exc}")


def main() -> None:
    """Запускает Desktop-клиент через выбранный источник данных."""
    global ACTIVE_SOURCE
    ACTIVE_SOURCE = build_source()
    if "--console" in sys.argv:
        run_console(ACTIVE_SOURCE)
    else:
        from gui import run_gui
        run_gui(ACTIVE_SOURCE)


if __name__ == "__main__":
    main()
