"""Главное окно приложения DocumentManager на Tkinter."""

import tkinter as tk
from tkinter import messagebox, ttk
from typing import Any, Optional, Sequence

import dialogs
from data_source import LocalDataSource
from utils import shorten

DESCRIPTION_LIMIT = 60


class DocumentManagerApp(tk.Tk):
    """Оконное приложение для управления документами."""

    def __init__(self, source=None) -> None:
        super().__init__()
        self.title("DocumentManager — система учёта документов")
        self.geometry("1050x620")
        self.minsize(860, 500)

        self.data_source = source or LocalDataSource()
        self._rows: Sequence[Sequence[Any]] = []
        self._rows_by_id: dict = {}
        self.current_user: dict = {}
        self.authenticated = False

        self._build_ui()
        if self._initialize_database() and self._login():
            self.refresh()

    def _login(self) -> bool:
        """Запрашивает вход; токен хранится только в памяти клиента."""
        if isinstance(self.data_source, LocalDataSource):
            self.current_user = self.data_source.current_user()
            self.authenticated = True
            self._apply_permissions()
            return True

        message = None
        for _ in range(3):
            credentials = dialogs.show_login_dialog(self, message)
            if credentials is None:
                return False
            try:
                self.current_user = self.data_source.login(*credentials)
            except Exception as exc:  # noqa: BLE001 — понятный ответ пользователю
                message = f"Ошибка входа: {exc}"
                continue
            self.authenticated = True
            self._apply_permissions()
            return True
        messagebox.showerror("Вход", "Слишком много неудачных попыток.")
        return False

    def _apply_permissions(self) -> None:
        """Ограничивает кнопки по роли (сервер всё проверяет самостоятельно)."""
        role = self.current_user.get("role", "viewer")
        can_write = role in {"admin", "editor"}
        for button in (self._add_button, self._edit_button,
                       self._delete_button):
            button.config(state="normal" if can_write else "disabled")
        # Вложения доступны только через API; в --local кнопка отключена.
        self._attachments_button.config(
            state="normal" if self._supports_attachments() else "disabled"
        )
        self.user_var.set(
            f"{self.current_user.get('username', '')} ({role})"
        )

    def _can_write(self) -> bool:
        return self.current_user.get("role") in {"admin", "editor"}

    def _supports_attachments(self) -> bool:
        return bool(getattr(self.data_source, "supports_attachments", False))

    def logout(self) -> None:
        """Выход: отзыв сессии и закрытие приложения."""
        if not messagebox.askyesno("Выход", "Выйти из приложения?"):
            return
        try:
            self.data_source.logout()
        except Exception:  # noqa: BLE001 — локально сессию всё равно забываем
            pass
        self.authenticated = False
        self.destroy()

    # ------------------------------------------------------------------
    # Интерфейс
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)

        header = ttk.Frame(self, padding=(12, 10))
        header.grid(row=0, column=0, sticky="ew")
        ttk.Label(
            header, text="Система учёта документов",
            font=("Segoe UI", 16, "bold")
        ).pack(side="left")
        ttk.Label(
            header, text="   вымышленные данные", foreground="gray"
        ).pack(side="left")
        self.user_var = tk.StringVar(value="")
        ttk.Label(header, textvariable=self.user_var).pack(side="right")

        toolbar = ttk.Frame(self, padding=(12, 0))
        toolbar.grid(row=1, column=0, sticky="ew")
        self._add_button = ttk.Button(
            toolbar, text="Добавить", command=self.add_document
        )
        self._add_button.pack(side="left", padx=(0, 6))
        self._edit_button = ttk.Button(
            toolbar, text="Редактировать", command=self.edit_document
        )
        self._edit_button.pack(side="left", padx=(0, 6))
        self._delete_button = ttk.Button(
            toolbar, text="Удалить", command=self.delete_document
        )
        self._delete_button.pack(side="left", padx=(0, 6))
        self._attachments_button = ttk.Button(
            toolbar, text="Вложения", command=self.open_attachments,
            state="disabled",
        )
        self._attachments_button.pack(side="left", padx=(0, 6))
        ttk.Button(toolbar, text="Обновить",
                   command=self.refresh).pack(side="left")
        ttk.Button(toolbar, text="Выйти", command=self.logout).pack(
            side="right"
        )

        search_box = ttk.Frame(toolbar, padding=(14, 0, 0, 0))
        search_box.pack(side="left")
        ttk.Label(search_box, text="Поиск:").pack(side="left")
        self.search_var = tk.StringVar()
        self.search_entry = ttk.Entry(
            search_box, textvariable=self.search_var, width=24
        )
        self.search_entry.pack(side="left", padx=(6, 6))
        self.search_entry.bind("<Return>", lambda event: self.search())
        ttk.Button(search_box, text="Найти", command=self.search).pack(
            side="left", padx=(0, 6)
        )
        ttk.Button(search_box, text="Сбросить",
                   command=self.clear_search).pack(side="left")

        table_frame = ttk.Frame(self, padding=(12, 10))
        table_frame.grid(row=2, column=0, sticky="nsew")
        table_frame.columnconfigure(0, weight=1)
        table_frame.rowconfigure(0, weight=1)

        columns = ("id", "title", "category", "date", "description", "status")
        headings = {
            "id": "ID", "title": "Название", "category": "Категория",
            "date": "Дата", "description": "Описание", "status": "Статус",
        }
        widths = {
            "id": 60, "title": 220, "category": 120,
            "date": 110, "description": 320, "status": 110,
        }
        self.tree = ttk.Treeview(
            table_frame, columns=columns, show="headings",
            selectmode="browse", height=18
        )
        for column in columns:
            self.tree.heading(column, text=headings[column])
            self.tree.column(
                column, width=widths[column], anchor="w",
                stretch=(column == "description")
            )

        scrollbar = ttk.Scrollbar(
            table_frame, orient="vertical", command=self.tree.yview
        )
        self.tree.configure(yscrollcommand=scrollbar.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.tree.bind("<Double-1>", lambda event: self.edit_document())

        status_frame = ttk.Frame(self, padding=(12, 8))
        status_frame.grid(row=3, column=0, sticky="ew")
        self.status_var = tk.StringVar(value="Готово.")
        ttk.Label(
            status_frame, textvariable=self.status_var, foreground="gray"
        ).pack(side="left")

    def _initialize_database(self) -> bool:
        """Проверяет источник данных, сообщая об ошибках."""
        try:
            self.data_source.initialize()
            return True
        except Exception as exc:  # noqa: BLE001 — сообщение пользователю
            messagebox.showerror(
                "Ошибка базы данных",
                f"Не удалось подготовить базу данных:\n{exc}",
                parent=self,
            )
            return False

    def _show_rows(self, rows: Sequence[Sequence[Any]], status: str) -> None:
        """Заполняет таблицу и обновляет строку состояния."""
        self._rows = list(rows)
        self._rows_by_id = {row[0]: row for row in self._rows}
        self.tree.delete(*self.tree.get_children())
        for row in self._rows:
            self.tree.insert(
                "", "end", iid=str(row[0]),
                values=(
                    row[0], row[1], row[2], row[3],
                    shorten(row[4], DESCRIPTION_LIMIT), row[5],
                ),
            )
        self.status_var.set(status)

    def _select(self, document_id: int) -> None:
        """Выделяет документ в таблице после изменения."""
        item = str(document_id)
        if self.tree.exists(item):
            self.tree.selection_set(item)
            self.tree.see(item)
            self.tree.focus(item)

    def _selected_document(self) -> Optional[Sequence[Any]]:
        """Возвращает выбранный документ или None."""
        selection = self.tree.selection()
        if not selection:
            messagebox.showinfo(
                "Выбор документа",
                "Выберите документ в таблице.",
                parent=self,
            )
            return None
        document = self._rows_by_id.get(int(selection[0]))
        if document is None:
            messagebox.showerror(
                "Ошибка", "Выбранный документ не найден в базе.",
                parent=self,
            )
            self.refresh()
        return document

    # ------------------------------------------------------------------
    # Действия
    # ------------------------------------------------------------------

    def refresh(self) -> None:
        """Перезагружает все документы из SQLite."""
        try:
            rows = self.data_source.get_all_documents()
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(
                "Ошибка базы данных",
                f"Не удалось загрузить документы:\n{exc}",
                parent=self,
            )
            return
        self._show_rows(rows, f"Записей: {len(rows)}. Показаны все документы.")

    def search(self) -> None:
        """Ищет документы по ключевому слову."""
        keyword = self.search_var.get().strip()
        if not keyword:
            self.refresh()
            return
        try:
            rows = self.data_source.search_documents(keyword)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(
                "Ошибка поиска", f"Не удалось выполнить поиск:\n{exc}",
                parent=self,
            )
            return
        self._show_rows(
            rows,
            f"Найдено документов: {len(rows)} по запросу «{keyword}».",
        )

    def clear_search(self) -> None:
        """Сбрасывает поиск и показывает все записи."""
        self.search_var.set("")
        self.refresh()

    def add_document(self) -> None:
        """Добавляет документ через диалоговую форму."""
        if not self._can_write():
            return
        data = dialogs.show_add_dialog(self)
        if data is None:
            return
        try:
            document_id = self.data_source.add_document(*data)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(
                "Ошибка базы данных",
                f"Не удалось добавить документ:\n{exc}",
                parent=self,
            )
            return
        self.refresh()
        self._select(document_id)
        self.status_var.set(f"Добавлен документ с ID {document_id}.")

    def edit_document(self) -> None:
        """Изменяет выбранный документ через форму с его данными."""
        if not self._can_write():
            return
        document = self._selected_document()
        if document is None:
            return
        data = dialogs.show_edit_dialog(self, document)
        if data is None:
            return
        try:
            changed = self.data_source.update_document(document[0], *data)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(
                "Ошибка базы данных",
                f"Не удалось изменить документ:\n{exc}",
                parent=self,
            )
            return
        if not changed:
            messagebox.showwarning(
                "Документ не найден",
                f"Документ с ID {document[0]} больше не существует.",
                parent=self,
            )
            self.refresh()
            return
        self.refresh()
        self._select(document[0])
        self.status_var.set(f"Документ с ID {document[0]} изменён.")

    def delete_document(self) -> None:
        """Удаляет выбранный документ после подтверждения."""
        if not self._can_write():
            return
        document = self._selected_document()
        if document is None:
            return
        if not dialogs.confirm_delete(self, document):
            return
        try:
            deleted = self.data_source.delete_document(document[0])
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(
                "Ошибка базы данных",
                f"Не удалось удалить документ:\n{exc}",
                parent=self,
            )
            return
        if not deleted:
            messagebox.showwarning(
                "Документ не найден",
                f"Документ с ID {document[0]} уже удалён.",
                parent=self,
            )
            self.refresh()
            return
        self.refresh()
        self.status_var.set(f"Документ с ID {document[0]} удалён.")

    def open_attachments(self) -> None:
        """Открывает список вложений выбранного документа."""
        if not self._supports_attachments():
            messagebox.showinfo(
                "Вложения",
                "Вложения доступны только при работе через REST API. "
                "Запустите приложение без флага --local.",
                parent=self,
            )
            return
        document = self._selected_document()
        if document is None:
            return
        dialogs.show_attachments_dialog(
            self, self.data_source, document, can_write=self._can_write()
        )


def run_gui(source=None) -> None:
    """Создаёт главное окно и запускает цикл событий."""
    app = DocumentManagerApp(source)
    if app.authenticated:
        app.mainloop()
    else:
        app.destroy()
