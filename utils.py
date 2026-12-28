"""Общие вспомогательные функции, используемые интерфейсами приложения."""

from datetime import datetime
from typing import Any, Optional

DATE_FORMAT = "%Y-%m-%d"


def is_non_empty(value: str) -> bool:
    """Проверяет, что строка содержит не только пробелы."""
    return bool(value.strip())


def is_valid_date(value: str) -> bool:
    """Проверяет формат ГГГГ-ММ-ДД и реальность даты."""
    try:
        datetime.strptime(value.strip(), DATE_FORMAT)
        return True
    except ValueError:
        return False


def parse_id(value: str) -> Optional[int]:
    """Возвращает положительный целый ID или None для некорректного ввода."""
    text = value.strip()
    if not text.isdigit():
        return None
    number = int(text)
    return number if number > 0 else None


def shorten(value: Any, limit: int) -> str:
    """Обрезает значение до заданной длины с многоточием."""
    text = str(value)
    return text if len(text) <= limit else text[:limit - 1] + "…"
