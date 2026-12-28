"""Диалоговые окна добавления, редактирования, вложений и подтверждения удаления."""

import os
import tkinter as tk
from datetime import datetime
from tkinter import filedialog, messagebox, ttk
from typing import Optional, Sequence, Tuple

from utils import is_non_empty, is_valid_date

CATEGORY_OPTIONS = ("Договор", "Счёт", "Отчёт", "Заявление")
STATUS_OPTIONS = ("Новый", "В работе", "Проверен", "Архив")

# Синхронизировано с backend/attachments.py и backend/config.py.
# Сервер остаётся единственным источником истины и проверяет лимиты сам.
ATTACHMENT_MAX_BYTES = 10 * 1024 * 1024
ALLOWED_ATTACHMENT_EXTENSIONS = (
    ".pdf", ".txt", ".csv", ".rtf",
    ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
    ".odt", ".ods", ".odp",
    ".png", ".jpg", ".jpeg", ".gif", ".webp",
)
ATTACHMENT_FILETYPES = (
    (
        "Документы и изображения",
        " ".join(f"*{extension}" for extension in ALLOWED_ATTACHMENT_EXTENSIONS),
    ),
    ("Все файлы", "*.*"),
)

# Название, категория, дата, описание, статус.
DocumentData = Tuple[str, str, str, str, str]


class DocumentDialog(tk.Toplevel):
    """Модальная форма добавления или редактирования документа."""

    def __init__(self, parent: tk.Misc, title: str,
                 document: Optional[Sequence] = None) -> None:
        super().__init__(parent)
        self.title(title)
        self.transient(parent)
        self.resizable(False, False)
        self.result: Optional[DocumentData] = None

        self._build_widgets(document)
        self._center(parent)
        self.grab_set()
        self.protocol("WM_DELETE_WINDOW", self._on_cancel)
        self._title_entry.focus_set()
        self.wait_window(self)

    def _build_widgets(self, document: Optional[Sequence]) -> None:
        form = ttk.Frame(self, padding=14)
        form.grid(row=0, column=0, sticky="nsew")
        form.columnconfigure(1, weight=1)

        values = document or ("", "", "", "", "", "")
        _, title, category, document_date, description, status = values

        self._title_entry = ttk.Entry(form, width=44)
        self._title_entry.insert(0, title)

        self._category_combo = ttk.Combobox(
            form, values=CATEGORY_OPTIONS, width=42
        )
        self._category_combo.set(category)

        self._date_entry = ttk.Entry(form, width=44)
        self._date_entry.insert(0, document_date)

        self._description_text = tk.Text(form, width=44, height=4, wrap="word")
        self._description_text.insert("1.0", description)

        self._status_combo = ttk.Combobox(
            form, values=STATUS_OPTIONS, width=42
        )
        self._status_combo.set(status)

        rows = (
            ("Название *", self._title_entry),
            ("Категория *", self._category_combo),
            ("Дата регистрации * (ГГГГ-ММ-ДД)", self._date_entry),
            ("Описание", self._description_text),
            ("Статус *", self._status_combo),
        )
        for row, (label, widget) in enumerate(rows):
            ttk.Label(form, text=label).grid(
                row=row, column=0, sticky="nw", pady=(6, 0)
            )
            widget.grid(row=row, column=1, sticky="ew", pady=(6, 0))

        for widget in (self._title_entry, self._category_combo,
                       self._date_entry, self._status_combo):
            widget.bind("<Return>", lambda event: self._on_save())

        buttons = ttk.Frame(self, padding=(14, 0, 14, 14))
        buttons.grid(row=1, column=0, sticky="e")
        ttk.Button(buttons, text="Сохранить", command=self._on_save).pack(
            side="left", padx=(0, 6)
        )
        ttk.Button(buttons, text="Отмена", command=self._on_cancel).pack(
            side="left"
        )

    def _center(self, parent: tk.Misc) -> None:
        """Размещает окно по центру родительского."""
        self.update_idletasks()
        width = self.winfo_width()
        height = self.winfo_height()
        x = parent.winfo_x() + (parent.winfo_width() - width) // 2
        y = parent.winfo_y() + (parent.winfo_height() - height) // 2
        self.geometry(f"+{max(x, 0)}+{max(y, 0)}")

    def _collect(self) -> Optional[DocumentData]:
        """Собирает и проверяет данные формы."""
        title = self._title_entry.get().strip()
        category = self._category_combo.get().strip()
        document_date = self._date_entry.get().strip()
        description = self._description_text.get("1.0", "end-1c").strip()
        status = self._status_combo.get().strip()

        required = (
            (title, "Название"),
            (category, "Категория"),
            (document_date, "Дата регистрации"),
            (status, "Статус"),
        )
        for value, name in required:
            if not value:
                messagebox.showerror(
                    "Проверка ввода",
                    f"Поле «{name}» не может быть пустым.",
                    parent=self,
                )
                return None

        if not is_valid_date(document_date):
            messagebox.showerror(
                "Проверка ввода",
                "Некорректная дата. Используйте формат ГГГГ-ММ-ДД, "
                "например 2026-12-11.",
                parent=self,
            )
            return None

        return title, category, document_date, description, status

    def _on_save(self) -> None:
        data = self._collect()
        if data is not None:
            self.result = data
            self.destroy()

    def _on_cancel(self) -> None:
        self.result = None
        self.destroy()


def show_add_dialog(parent: tk.Misc) -> Optional[DocumentData]:
    """Открывает форму добавления; возвращает данные или None."""
    dialog = DocumentDialog(parent, "Добавление документа")
    return dialog.result


def show_edit_dialog(parent: tk.Misc,
                     document: Sequence) -> Optional[DocumentData]:
    """Открывает форму с данными документа; возвращает данные или None."""
    dialog = DocumentDialog(parent, "Редактирование документа", document)
    return dialog.result


def confirm_delete(parent: tk.Misc, document: Sequence) -> bool:
    """Запрашивает подтверждение удаления документа."""
    return messagebox.askyesno(
        "Подтверждение удаления",
        f"Удалить документ «{document[1]}» (ID {document[0]})?",
        parent=parent,
    )


class LoginDialog(tk.Toplevel):
    """Модальное окно входа. Пароль не сохраняется в виджете после входа."""

    def __init__(self, parent: tk.Misc, message: Optional[str] = None) -> None:
        super().__init__(parent)
        self.title("Вход в DocumentManager")
        self.transient(parent)
        self.resizable(False, False)
        self.result: Optional[Tuple[str, str]] = None

        form = ttk.Frame(self, padding=16)
        form.grid(row=0, column=0, sticky="nsew")
        form.columnconfigure(1, weight=1)

        ttk.Label(form, text="Логин:").grid(
            row=0, column=0, sticky="w", pady=(0, 8)
        )
        ttk.Label(form, text="Пароль:").grid(
            row=1, column=0, sticky="w", pady=(0, 8)
        )
        self._username = ttk.Entry(form, width=30)
        self._password = ttk.Entry(form, width=30, show="*")
        self._username.grid(row=0, column=1, sticky="ew", pady=(0, 8))
        self._password.grid(row=1, column=1, sticky="ew", pady=(0, 8))

        if message:
            ttk.Label(form, text=message, foreground="#b00020").grid(
                row=2, column=0, columnspan=2, sticky="w", pady=(0, 8)
            )

        buttons = ttk.Frame(self, padding=(16, 0, 16, 16))
        buttons.grid(row=1, column=0, sticky="e")
        ttk.Button(buttons, text="Войти", command=self._on_login).pack(
            side="left", padx=(0, 6)
        )
        ttk.Button(buttons, text="Отмена", command=self._on_cancel).pack(
            side="left"
        )

        self._username.focus_set()
        self._password.bind("<Return>", lambda event: self._on_login())
        self.protocol("WM_DELETE_WINDOW", self._on_cancel)
        self._center(parent)
        self.grab_set()
        self.wait_window(self)

    def _center(self, parent: tk.Misc) -> None:
        self.update_idletasks()
        width = self.winfo_width()
        height = self.winfo_height()
        x = parent.winfo_x() + (parent.winfo_width() - width) // 2
        y = parent.winfo_y() + (parent.winfo_height() - height) // 2
        self.geometry(f"+{max(x, 0)}+{max(y, 0)}")

    def _on_login(self) -> None:
        username = self._username.get().strip()
        password = self._password.get()
        if not is_non_empty(username) or not password:
            messagebox.showerror(
                "Проверка ввода",
                "Введите логин и пароль.",
                parent=self,
            )
            return
        self.result = (username, password)
        self._password.delete(0, "end")
        self.destroy()

    def _on_cancel(self) -> None:
        self.result = None
        self.destroy()


def show_login_dialog(parent: tk.Misc,
                      message: Optional[str] = None
                      ) -> Optional[Tuple[str, str]]:
    """Открывает окно входа; возвращает (логин, пароль) или None."""
    dialog = LoginDialog(parent, message)
    return dialog.result


def format_file_size(size_bytes: int) -> str:
    """Размер файла для списка вложений."""
    if size_bytes >= 1024 * 1024:
        return f"{size_bytes / (1024 * 1024):.2f} МБ"
    if size_bytes >= 1024:
        return f"{size_bytes / 1024:.1f} КБ"
    return f"{size_bytes} Б"


def format_attachment_time(value: str) -> str:
    """Показывает время загрузки в локальном часовом поясе (или как есть)."""
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return moment.astimezone().strftime("%d.%m.%Y %H:%M")
    except (TypeError, ValueError):
        return str(value)


class AttachmentsDialog(tk.Toplevel):
    """Список вложений документа: загрузка, скачивание и удаление."""

    def __init__(self, parent: tk.Misc, data_source, document: Sequence,
                 *, can_write: bool = False) -> None:
        super().__init__(parent)
        self.data_source = data_source
        self.document = tuple(document)
        self.document_id = int(document[0])
        self.can_write = can_write
        self._items: list[dict] = []
        self._items_by_iid: dict[str, dict] = {}

        self.title(f"Вложения — документ №{self.document_id}")
        self.transient(parent)
        self.geometry("780x470")
        self.minsize(620, 360)

        self._build_widgets()
        self._reload()
        self._center(parent)
        self.grab_set()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.wait_window(self)

    def _build_widgets(self) -> None:
        container = ttk.Frame(self, padding=14)
        container.pack(fill="both", expand=True)
        container.columnconfigure(0, weight=1)
        container.rowconfigure(2, weight=1)

        title = self.document[1] if len(self.document) > 1 else ""
        ttk.Label(
            container, text=f"Документ: {title}",
            font=("Segoe UI", 11, "bold"),
        ).grid(row=0, column=0, sticky="w")
        allowed = ", ".join(
            extension.lstrip(".") for extension in ALLOWED_ATTACHMENT_EXTENSIONS
        )
        ttk.Label(
            container,
            text=(
                f"Разрешены: {allowed}. Лимит размера: "
                f"{format_file_size(ATTACHMENT_MAX_BYTES)}."
            ),
            foreground="gray", wraplength=720, justify="left",
        ).grid(row=1, column=0, sticky="w", pady=(4, 10))

        table_frame = ttk.Frame(container)
        table_frame.grid(row=2, column=0, sticky="nsew")
        table_frame.columnconfigure(0, weight=1)
        table_frame.rowconfigure(0, weight=1)

        columns = ("id", "filename", "size", "uploaded_at", "uploaded_by")
        headings = {
            "id": "ID", "filename": "Имя файла", "size": "Размер",
            "uploaded_at": "Загружен", "uploaded_by": "Автор",
        }
        widths = {
            "id": 45, "filename": 320, "size": 90,
            "uploaded_at": 135, "uploaded_by": 100,
        }
        self.tree = ttk.Treeview(
            table_frame, columns=columns, show="headings",
            selectmode="browse", height=12,
        )
        for column in columns:
            self.tree.heading(column, text=headings[column])
            self.tree.column(
                column, width=widths[column], anchor="w",
                stretch=(column == "filename"),
            )
        scrollbar = ttk.Scrollbar(
            table_frame, orient="vertical", command=self.tree.yview
        )
        self.tree.configure(yscrollcommand=scrollbar.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.tree.bind("<Double-1>", lambda event: self._download())

        self.status_var = tk.StringVar(value="Загрузка списка вложений…")
        ttk.Label(
            container, textvariable=self.status_var, foreground="gray"
        ).grid(row=3, column=0, sticky="w", pady=(8, 8))

        buttons = ttk.Frame(container)
        buttons.grid(row=4, column=0, sticky="ew")
        self.upload_button = ttk.Button(
            buttons, text="Загрузить файл…", command=self._upload,
            state="normal" if self.can_write else "disabled",
        )
        self.upload_button.pack(side="left", padx=(0, 6))
        self.download_button = ttk.Button(
            buttons, text="Скачать…", command=self._download
        )
        self.download_button.pack(side="left", padx=(0, 6))
        self.delete_button = ttk.Button(
            buttons, text="Удалить", command=self._delete,
            state="normal" if self.can_write else "disabled",
        )
        self.delete_button.pack(side="left")
        ttk.Button(
            buttons, text="Закрыть", command=self._on_close
        ).pack(side="right")

    def _center(self, parent: tk.Misc) -> None:
        self.update_idletasks()
        width = self.winfo_width()
        height = self.winfo_height()
        x = parent.winfo_x() + (parent.winfo_width() - width) // 2
        y = parent.winfo_y() + (parent.winfo_height() - height) // 2
        self.geometry(f"+{max(x, 0)}+{max(y, 0)}")

    def _reload(self, select_id: Optional[int] = None) -> None:
        try:
            items = self.data_source.list_attachments(self.document_id)
        except Exception as exc:  # noqa: BLE001 — сообщение пользователю
            items = []
            messagebox.showerror(
                "Вложения",
                f"Не удалось загрузить список вложений:\n{exc}",
                parent=self,
            )
        self._items = list(items)
        self._items_by_iid = {}
        self.tree.delete(*self.tree.get_children())
        for item in self._items:
            iid = str(item["id"])
            self._items_by_iid[iid] = item
            self.tree.insert(
                "", "end", iid=iid,
                values=(
                    item["id"],
                    item["filename"],
                    format_file_size(item["size_bytes"]),
                    format_attachment_time(item.get("uploaded_at", "")),
                    item.get("uploaded_by") or "—",
                ),
            )
        if select_id is not None and str(select_id) in self._items_by_iid:
            self.tree.selection_set(str(select_id))
            self.tree.focus(str(select_id))
        if self._items:
            self.status_var.set(f"Вложений: {len(self._items)}.")
        elif self.can_write:
            self.status_var.set(
                "Вложений нет. Нажмите «Загрузить файл…», чтобы прикрепить файл."
            )
        else:
            self.status_var.set("Вложений нет.")

    def _selected_attachment(self) -> Optional[dict]:
        selection = self.tree.selection()
        if not selection:
            messagebox.showinfo(
                "Выбор вложения",
                "Выберите вложение в списке.",
                parent=self,
            )
            return None
        return self._items_by_iid.get(selection[0])

    def _upload(self) -> None:
        if not self.can_write:
            return
        file_path = filedialog.askopenfilename(
            title="Выберите файл для загрузки",
            filetypes=ATTACHMENT_FILETYPES,
            parent=self,
        )
        if not file_path:
            return
        filename = os.path.basename(file_path)
        extension = os.path.splitext(filename)[1].lower()
        if extension not in ALLOWED_ATTACHMENT_EXTENSIONS:
            messagebox.showerror(
                "Проверка файла",
                "Недопустимый тип файла. Выберите документ или изображение "
                "из списка разрешённых форматов.",
                parent=self,
            )
            return
        try:
            size = os.path.getsize(file_path)
        except OSError as exc:
            messagebox.showerror(
                "Ошибка файла", f"Не удалось прочитать файл:\n{exc}",
                parent=self,
            )
            return
        if size <= 0:
            messagebox.showerror(
                "Проверка файла", "Пустой файл загружать нельзя.",
                parent=self,
            )
            return
        if size > ATTACHMENT_MAX_BYTES:
            messagebox.showerror(
                "Проверка файла",
                "Файл превышает лимит "
                f"{format_file_size(ATTACHMENT_MAX_BYTES)}.",
                parent=self,
            )
            return
        try:
            created = self.data_source.upload_attachment(
                self.document_id, file_path
            )
        except Exception as exc:  # noqa: BLE001 — сообщение пользователю
            messagebox.showerror(
                "Ошибка загрузки",
                f"Не удалось загрузить файл:\n{exc}",
                parent=self,
            )
            return
        new_id = created.get("id") if isinstance(created, dict) else None
        self._reload(select_id=new_id)
        self.status_var.set(
            f"Файл «{filename}» загружен. Вложений: {len(self._items)}."
        )

    def _download(self) -> None:
        item = self._selected_attachment()
        if item is None:
            return
        target_path = filedialog.asksaveasfilename(
            title="Сохранить вложение",
            initialfile=item["filename"],
            parent=self,
        )
        if not target_path:
            return
        try:
            content = self.data_source.download_attachment(
                self.document_id, item["id"]
            )
        except Exception as exc:  # noqa: BLE001 — сообщение пользователю
            messagebox.showerror(
                "Ошибка скачивания",
                f"Не удалось скачать вложение:\n{exc}",
                parent=self,
            )
            return
        try:
            with open(target_path, "wb") as target:
                target.write(content)
        except OSError as exc:
            messagebox.showerror(
                "Ошибка сохранения",
                f"Не удалось сохранить файл:\n{exc}",
                parent=self,
            )
            return
        self.status_var.set(
            f"Файл «{item['filename']}» сохранён: {target_path}"
        )

    def _delete(self) -> None:
        if not self.can_write:
            return
        item = self._selected_attachment()
        if item is None:
            return
        if not messagebox.askyesno(
            "Удаление вложения",
            f"Удалить вложение «{item['filename']}»?",
            parent=self,
        ):
            return
        try:
            self.data_source.delete_attachment(
                self.document_id, item["id"]
            )
        except Exception as exc:  # noqa: BLE001 — сообщение пользователю
            messagebox.showerror(
                "Ошибка удаления",
                f"Не удалось удалить вложение:\n{exc}",
                parent=self,
            )
            return
        self._reload()
        self.status_var.set(
            f"Вложение «{item['filename']}» удалено. "
            f"Вложений: {len(self._items)}."
        )

    def _on_close(self) -> None:
        self.destroy()


def show_attachments_dialog(parent: tk.Misc, data_source,
                            document: Sequence,
                            *, can_write: bool = False) -> None:
    """Открывает модальный список вложений выбранного документа."""
    AttachmentsDialog(parent, data_source, document, can_write=can_write)
