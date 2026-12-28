"""Report export to Excel (XLSX) and PDF."""

from __future__ import annotations

import io
from datetime import datetime
from pathlib import Path
from typing import Any


def _period_label(date_from: str | None, date_to: str | None) -> str:
    if date_from and date_to:
        return f"{date_from} — {date_to}"
    if date_from:
        return f"с {date_from}"
    if date_to:
        return f"по {date_to}"
    return "за весь период"


def build_excel(data: dict, *, date_from: str | None = None,
                date_to: str | None = None) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    workbook = Workbook()
    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="4569E8")
    bold = Font(bold=True)

    def style_sheet(sheet: Any, widths: list[int]) -> None:
        for row in sheet.iter_rows(min_row=1, max_row=1):
            for cell in row:
                cell.font = header_font
                cell.fill = header_fill
                cell.alignment = Alignment(vertical="center")
        for index, width in enumerate(widths, start=1):
            letter = sheet.cell(row=1, column=index).column_letter
            sheet.column_dimensions[letter].width = width
        sheet.freeze_panes = "A2"

    summary = workbook.active
    summary.title = "Сводка"
    summary.append(["Показатель", "Значение"])
    period = _period_label(date_from, date_to)
    docs = data["documents"]
    corr = data["correspondence"]
    contracts = data["contracts"]
    approvals = data["approvals"]
    rows = [
        ("Период", period),
        ("Сформирован", datetime.now().strftime("%d.%m.%Y %H:%M")),
        ("Всего документов", docs["total"]),
        ("Активных документов", docs["active"]),
        ("Архивных документов", docs["archived"]),
        ("Входящих писем", corr["incoming"]),
        ("Исходящих писем", corr["outgoing"]),
        ("Просроченных писем", corr["overdue"]),
        ("Договоров", contracts["total"]),
        ("Договоров истекает в 30 дней", contracts["expiring_soon"]),
        ("Просроченных договоров", contracts["expired"]),
        ("Маршрутов согласования", approvals["total"]),
        ("Согласовано", approvals["approved"]),
        ("Отклонено", approvals["rejected"]),
        ("Возвращено на доработку", approvals["returned"]),
        ("В процессе", approvals["in_progress"]),
        ("Среднее время согласования, ч", approvals.get("avg_completion_hours") or "—"),
    ]
    for row in rows:
        summary.append(list(row))
    for row in summary.iter_rows(min_row=2, max_row=summary.max_row):
        row[0].font = bold
    style_sheet(summary, [42, 46])

    def add_table(title: str, headers: list[str], table_rows: list[list[Any]],
                  widths: list[int]) -> None:
        sheet = workbook.create_sheet(title)
        sheet.append(headers)
        for row in table_rows:
            sheet.append(row)
        style_sheet(sheet, widths)

    add_table(
        "По филиалам", ["Филиал", "Документов"],
        [[item["label"], item["count"]] for item in docs["by_branch"]], [42, 16],
    )
    add_table(
        "По подразделениям", ["Подразделение", "Документов"],
        [[item["label"], item["count"]] for item in docs["by_department"]], [48, 16],
    )
    add_table(
        "По категориям", ["Категория", "Документов"],
        [[item["label"], item["count"]] for item in docs["by_category"]], [34, 16],
    )
    add_table(
        "По статусам", ["Статус", "Документов"],
        [[item["label"], item["count"]] for item in docs["by_status"]], [34, 16],
    )
    add_table(
        "По авторам", ["Автор", "Документов"],
        [[item["username"], item["documents"]] for item in docs["by_author"]], [34, 16],
    )
    add_table(
        "Активность пользователей", ["Пользователь", "Действий"],
        [[item["username"], item["actions"]] for item in data["user_activity"]],
        [34, 16],
    )
    add_table(
        "Корреспонденция по статусам", ["Статус", "Писем"],
        [[item["label"], item["count"]] for item in corr["by_status"]], [34, 16],
    )
    add_table(
        "Динамика по месяцам",
        ["Месяц", "Документы", "Входящие", "Исходящие", "Договоры"],
        [[m["month"], m["documents"], m["incoming"], m["outgoing"], m["contracts"]]
         for m in data["monthly"]],
        [14, 14, 14, 14, 14],
    )
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


_FONT_CANDIDATES = (
    "C:/Windows/Fonts/arial.ttf",
    "C:/Windows/Fonts/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans.ttf",
    "/Library/Fonts/Arial Unicode.ttf",
)


def _find_font() -> str | None:
    for candidate in _FONT_CANDIDATES:
        if Path(candidate).is_file():
            return candidate
    return None


def build_pdf(data: dict, *, date_from: str | None = None,
              date_to: str | None = None) -> bytes:
    from fpdf import FPDF

    pdf = FPDF(orientation="P", unit="mm", format="A4")
    pdf.set_auto_page_break(auto=True, margin=15)
    font_path = _find_font()
    if font_path:
        pdf.add_font("ReportFont", "", font_path)
        font_family = "ReportFont"
    else:
        font_family = "Helvetica"
    pdf.add_page()
    pdf.set_font(font_family, size=16)
    pdf.cell(0, 9, "DocumentManager — отчёт и аналитика", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font(font_family, size=9)
    pdf.set_text_color(90, 100, 120)
    pdf.cell(
        0, 6,
        f"Период: {_period_label(date_from, date_to)} · "
        f"Сформирован: {datetime.now().strftime('%d.%m.%Y %H:%M')}",
        new_x="LMARGIN", new_y="NEXT",
    )
    pdf.set_text_color(30, 40, 60)

    def heading(title: str) -> None:
        pdf.ln(3)
        pdf.set_font(font_family, size=12)
        pdf.cell(0, 7, title, new_x="LMARGIN", new_y="NEXT")
        pdf.set_font(font_family, size=9)

    def table(headers: list[str], rows: list[list[Any]], widths: list[int]) -> None:
        pdf.set_font(font_family, size=9)
        for header, width in zip(headers, widths):
            pdf.cell(width, 6, str(header), border=1)
        pdf.ln()
        for row in rows or [["—"] + [""] * (len(headers) - 1)]:
            if pdf.get_y() > 275:
                pdf.add_page()
            for value, width in zip(row, widths):
                text = "" if value is None else str(value)
                while text and pdf.get_string_width(text) > width - 2:
                    text = text[:-2]
                pdf.cell(width, 6, text, border=1)
            pdf.ln()

    docs = data["documents"]
    corr = data["correspondence"]
    contracts = data["contracts"]
    approvals = data["approvals"]

    heading("Ключевые показатели")
    table(
        ["Показатель", "Значение"],
        [
            ["Всего документов", docs["total"]],
            ["Активных документов", docs["active"]],
            ["Архивных документов", docs["archived"]],
            ["Входящих писем", corr["incoming"]],
            ["Исходящих писем", corr["outgoing"]],
            ["Просроченных писем", corr["overdue"]],
            ["Договоров", contracts["total"]],
            ["Истекает в 30 дней", contracts["expiring_soon"]],
            ["Просрочено договоров", contracts["expired"]],
            ["Согласовано", approvals["approved"]],
            ["Отклонено", approvals["rejected"]],
            ["Возвращено на доработку", approvals["returned"]],
            ["В процессе", approvals["in_progress"]],
            ["Среднее время согласования, ч",
             approvals.get("avg_completion_hours") or "—"],
        ],
        [110, 80],
    )
    heading("Документы по филиалам")
    table(["Филиал", "Документов"],
          [[i["label"], i["count"]] for i in docs["by_branch"]], [130, 60])
    heading("Документы по подразделениям")
    table(["Подразделение", "Документов"],
          [[i["label"], i["count"]] for i in docs["by_department"]], [130, 60])
    heading("Распределение по категориям")
    table(["Категория", "Документов"],
          [[i["label"], i["count"]] for i in docs["by_category"]], [130, 60])
    heading("Распределение по статусам")
    table(["Статус", "Документов"],
          [[i["label"], i["count"]] for i in docs["by_status"]], [130, 60])
    heading("Активность пользователей")
    table(["Пользователь", "Действий"],
          [[i["username"], i["actions"]] for i in data["user_activity"]],
          [130, 60])
    heading("Динамика по месяцам")
    table(
        ["Месяц", "Документы", "Входящие", "Исходящие", "Договоры"],
        [[m["month"], m["documents"], m["incoming"], m["outgoing"], m["contracts"]]
         for m in data["monthly"]],
        [38, 38, 38, 38, 38],
    )
    output = pdf.output()
    return bytes(output)
