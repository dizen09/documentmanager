"""Contracts registry with expiry warnings and filters."""

from __future__ import annotations

import sqlite3
import time
from datetime import date
from pathlib import Path
from typing import Any

from .correspondence_repository import _open_immediate
from .db import connect
from .organization_repository import scope_sql
from .repository import utc_now

SORT_FIELDS = {
    "created_at": "c.created_at",
    "updated_at": "c.updated_at",
    "end_date": "c.end_date",
    "signed_date": "c.signed_date",
    "title": "c.title",
    "counterparty": "c.counterparty",
    "number": "c.number",
    "amount": "c.amount",
    "status": "c.status",
}


class ContractError(ValueError):
    """Invalid contract data (HTTP 400)."""


_SELECT = (
    "SELECT c.*, b.name AS branch_name, d.name AS department_name "
    "FROM contracts c LEFT JOIN branches b ON b.id = c.branch_id "
    "LEFT JOIN departments d ON d.id = c.department_id"
)


def _as_contract(row: Any, today: str | None = None, warning_days: int = 30) -> dict:
    data = dict(row)
    current = today or date.today().isoformat()
    end_date = data.get("end_date")
    data["days_left"] = None
    data["is_expiring"] = False
    data["is_expired"] = False
    if end_date:
        try:
            delta = (date.fromisoformat(end_date) - date.fromisoformat(current)).days
        except ValueError:
            delta = None
        if delta is not None:
            data["days_left"] = delta
            active_status = data.get("status") not in ("Расторгнут", "Завершён")
            data["is_expired"] = delta < 0 and active_status
            data["is_expiring"] = 0 <= delta <= warning_days and active_status
    return data


def _next_contract_number(connection: Any, year: int) -> str:
    row = connection.execute(
        "SELECT last_number FROM registration_counters WHERE kind = 'contract' AND year = ?",
        (year,),
    ).fetchone()
    next_number = (row["last_number"] if row else 0) + 1
    if row is None:
        connection.execute(
            "INSERT INTO registration_counters (kind, year, last_number) VALUES ('contract', ?, ?)",
            (year, next_number),
        )
    else:
        connection.execute(
            "UPDATE registration_counters SET last_number = ? "
            "WHERE kind = 'contract' AND year = ?",
            (next_number, year),
        )
    return f"ДГ-{year}-{next_number:04d}"


def create_contract(db_path: Path, data: dict, actor: str | None) -> dict:
    title = (data.get("title") or "").strip()
    counterparty = (data.get("counterparty") or "").strip()
    if not title:
        raise ContractError("Название договора обязательно")
    if not counterparty:
        raise ContractError("Контрагент обязателен")
    number = (data.get("number") or "").strip()
    signed_date = data.get("signed_date") or None
    year_source = signed_date or date.today().isoformat()
    try:
        year = int(year_source[:4])
    except ValueError:
        year = date.today().year
    now = utc_now()
    amount = data.get("amount")
    last_error: Exception | None = None
    for attempt in range(6):
        connection = _open_immediate(db_path)
        try:
            connection.execute("BEGIN IMMEDIATE")
            contract_number = number or _next_contract_number(connection, year)
            cursor = connection.execute(
                """INSERT INTO contracts
                   (number, title, counterparty, signed_date, end_date, amount,
                    currency, responsible, status, description, created_by,
                    created_at, updated_by, updated_at, branch_id, department_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    contract_number[:100],
                    title[:500],
                    counterparty[:250],
                    signed_date,
                    data.get("end_date") or None,
                    amount,
                    (data.get("currency") or "KZT").strip()[:10] or "KZT",
                    (data.get("responsible") or "").strip()[:150],
                    (data.get("status") or "Действует").strip()[:50],
                    (data.get("description") or "").strip()[:5000],
                    actor,
                    now,
                    actor,
                    now,
                    data.get("branch_id"),
                    data.get("department_id"),
                ),
            )
            contract_id = cursor.lastrowid
            connection.execute("COMMIT")
            break
        except sqlite3.IntegrityError as exc:
            try:
                connection.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise ContractError("Договор с таким номером уже существует") from exc
        except sqlite3.OperationalError as exc:
            try:
                connection.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            if "locked" in str(exc).lower() or "busy" in str(exc).lower():
                last_error = exc
                time.sleep(0.05 * (attempt + 1))
                continue
            raise
        except BaseException:
            try:
                connection.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            connection.close()
    else:  # pragma: no cover
        raise ContractError("Не удалось сохранить договор из-за занятости базы данных") from last_error
    result = get_contract(db_path, contract_id)
    assert result is not None
    return result


def get_contract(db_path: Path, contract_id: int, warning_days: int = 30) -> dict | None:
    with connect(db_path) as connection:
        row = connection.execute(
            f"{_SELECT} WHERE c.id = ?", (contract_id,)
        ).fetchone()
    return _as_contract(row, warning_days=warning_days) if row else None


def list_contracts(
    db_path: Path,
    *,
    status: str | None = None,
    search: str | None = None,
    counterparty: str | None = None,
    responsible: str | None = None,
    branch_id: int | None = None,
    department_id: int | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    expiring_days: int | None = None,
    expired_only: bool = False,
    scope: dict | None = None,
    sort_by: str = "created_at",
    sort_dir: str = "desc",
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[dict], int]:
    clauses: list[str] = []
    params: list[Any] = []
    if status:
        clauses.append("c.status = ?")
        params.append(status)
    if counterparty:
        clauses.append("c.counterparty = ?")
        params.append(counterparty)
    if responsible:
        clauses.append("c.responsible = ?")
        params.append(responsible)
    if branch_id is not None:
        clauses.append("c.branch_id = ?")
        params.append(branch_id)
    if department_id is not None:
        clauses.append("c.department_id = ?")
        params.append(department_id)
    if date_from:
        clauses.append("COALESCE(c.signed_date, date(c.created_at, 'localtime'), substr(c.created_at, 1, 10)) >= ?")
        params.append(date_from)
    if date_to:
        clauses.append("COALESCE(c.signed_date, date(c.created_at, 'localtime'), substr(c.created_at, 1, 10)) <= ?")
        params.append(date_to)
    if search:
        escaped = (
            search.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        )
        pattern = f"%{escaped}%"
        clauses.append(
            "(c.number LIKE ? ESCAPE '\\' OR c.title LIKE ? ESCAPE '\\' "
            "OR c.counterparty LIKE ? ESCAPE '\\' OR c.responsible LIKE ? ESCAPE '\\' "
            "OR c.description LIKE ? ESCAPE '\\')"
        )
        params.extend([pattern] * 5)
    if expiring_days is not None:
        today = date.today().isoformat()
        try:
            from datetime import timedelta
            limit_date = (date.today() + timedelta(days=expiring_days)).isoformat()
        except Exception:  # pragma: no cover
            limit_date = today
        clauses.append(
            "c.end_date IS NOT NULL AND c.end_date >= ? AND c.end_date <= ? "
            "AND c.status NOT IN ('Расторгнут', 'Завершён')"
        )
        params.extend([today, limit_date])
    if expired_only:
        clauses.append(
            "c.end_date IS NOT NULL AND c.end_date < ? "
            "AND c.status NOT IN ('Расторгнут', 'Завершён')"
        )
        params.append(date.today().isoformat())
    if scope:
        condition, scope_params = scope_sql(scope, "c")
        if condition:
            clauses.append(condition)
            params.extend(scope_params)
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    order_column = SORT_FIELDS.get(sort_by, "c.created_at")
    direction = "ASC" if str(sort_dir).lower() == "asc" else "DESC"
    with connect(db_path) as connection:
        total = connection.execute(
            f"SELECT COUNT(*) FROM contracts c{where}", params
        ).fetchone()[0]
        rows = connection.execute(
            f"{_SELECT}{where} ORDER BY {order_column} {direction}, c.id {direction} "
            "LIMIT ? OFFSET ?",
            [*params, limit, offset],
        ).fetchall()
    warning = expiring_days if expiring_days is not None else 30
    return [_as_contract(row, warning_days=warning) for row in rows], total


def update_contract(
    db_path: Path, contract_id: int, data: dict, actor: str | None
) -> dict | None:
    existing = get_contract(db_path, contract_id)
    if existing is None:
        return None
    allowed = (
        "number", "title", "counterparty", "signed_date", "end_date",
        "amount", "currency", "responsible", "status", "description",
        "branch_id", "department_id",
    )
    updates = {key: data[key] for key in allowed if key in data}
    if "title" in updates:
        updates["title"] = (updates["title"] or "").strip()[:500]
        if not updates["title"]:
            raise ContractError("Название договора обязательно")
    if "counterparty" in updates:
        updates["counterparty"] = (updates["counterparty"] or "").strip()[:250]
        if not updates["counterparty"]:
            raise ContractError("Контрагент обязателен")
    if "number" in updates:
        updates["number"] = (updates["number"] or "").strip()[:100]
        if not updates["number"]:
            raise ContractError("Номер договора обязателен")
    if "description" in updates:
        updates["description"] = (updates["description"] or "").strip()[:5000]
    if "responsible" in updates:
        updates["responsible"] = (updates["responsible"] or "").strip()[:150]
    if "status" in updates:
        updates["status"] = (updates["status"] or "Действует").strip()[:50]
    now = utc_now()
    columns = ", ".join(f"{key} = ?" for key in updates)
    params = list(updates.values())
    if columns:
        columns += ", "
    with connect(db_path) as connection:
        try:
            connection.execute(
                f"UPDATE contracts SET {columns}updated_by = ?, updated_at = ? "
                "WHERE id = ?",
                [*params, actor, now, contract_id],
            )
        except sqlite3.IntegrityError as exc:
            raise ContractError("Договор с таким номером уже существует") from exc
    return get_contract(db_path, contract_id)


def delete_contract(db_path: Path, contract_id: int) -> bool:
    with connect(db_path) as connection:
        cursor = connection.execute(
            "DELETE FROM contracts WHERE id = ?", (contract_id,)
        )
        return cursor.rowcount > 0


def contract_filters(db_path: Path, scope: dict | None = None) -> dict:
    clauses = []
    params: list[Any] = []
    if scope:
        condition, scope_params = scope_sql(scope, "c")
        if condition:
            clauses.append(condition)
            params.extend(scope_params)
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    with connect(db_path) as connection:
        statuses = connection.execute(
            f"SELECT DISTINCT c.status FROM contracts c{where} ORDER BY c.status",
            params,
        ).fetchall()
        counterparties = connection.execute(
            f"SELECT DISTINCT c.counterparty FROM contracts c{where} ORDER BY c.counterparty",
            params,
        ).fetchall()
        responsibles = connection.execute(
            f"SELECT DISTINCT c.responsible FROM contracts c{where} "
            "AND c.responsible != '' ORDER BY c.responsible"
            if where else
            "SELECT DISTINCT c.responsible FROM contracts c "
            "WHERE c.responsible != '' ORDER BY c.responsible",
            params if where else [],
        ).fetchall()
    return {
        "statuses": [row["status"] for row in statuses if row["status"]],
        "counterparties": [
            row["counterparty"] for row in counterparties if row["counterparty"]
        ],
        "responsibles": [row["responsible"] for row in responsibles],
    }
