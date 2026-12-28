"""Комплексное тестирование DocumentManager.

Тесты используют временные базы и подставные диалоги, поэтому не
изменяют основную базу documents.db и не требуют участия пользователя.
"""

import builtins
import gc
import io
import os
import sqlite3
import sys
import tempfile
import time
import tkinter as tk
import unittest
from contextlib import redirect_stdout
from unittest import mock

import database
import dialogs
import gui
import main
import utils

# На Windows Tcl иначе ищет свои библиотеки относительно argv[0]; под pytest
# это приводит к «Can't find a usable init.tcl/tk.tcl» при повторном создании
# Tk-окон. Явно указываем каталоги библиотек из установки Python.
_TCL_ROOT = os.path.join(sys.base_prefix, "tcl")
for _env_name, _dir_name in (("TCL_LIBRARY", "tcl8.6"), ("TK_LIBRARY", "tk8.6")):
    _candidate = os.path.join(_TCL_ROOT, _dir_name)
    if os.path.isdir(_candidate):
        os.environ.setdefault(_env_name, _candidate)


def _make_tk_root():
    # На Windows Tcl иногда транзиентно не открывает собственные .tcl/.msg-файлы
    # (ложное «no such file»/«couldn't read file» при создании очередного
    # интерпретатора). Несколько повторов устраняют этот сбой окружения,
    # не скрывая реальное отсутствие Tk: после исчерпания попыток ошибка
    # пробрасывается как обычно.
    last_error = None
    for attempt in range(5):
        try:
            return tk.Tk()
        except tk.TclError as exc:
            last_error = exc
            if attempt < 4:
                time.sleep(0.1 * (attempt + 1))
    raise last_error


def _make_gui_app(*args, **kwargs):
    last_error = None
    for attempt in range(5):
        try:
            return gui.DocumentManagerApp(*args, **kwargs)
        except tk.TclError as exc:
            last_error = exc
            if attempt < 4:
                time.sleep(0.1 * (attempt + 1))
    raise last_error


class DatabaseTests(unittest.TestCase):
    """Операции с SQLite, транзакции и обработка ошибок."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_name = database.DB_NAME
        database.DB_NAME = os.path.join(
            self.temp_dir.name, "test_documents.db"
        )
        database.initialize_database()

    def tearDown(self):
        database.DB_NAME = self.original_db_name
        self.temp_dir.cleanup()

    def test_initial_data_and_no_duplicates(self):
        self.assertEqual(len(database.get_all_documents()), 3)
        database.initialize_database()
        self.assertEqual(len(database.get_all_documents()), 3)

    def test_initialize_database_does_not_restore_deleted_documents(self):
        for row in database.get_all_documents():
            self.assertTrue(database.delete_document(row[0]))
        self.assertEqual(database.get_all_documents(), [])
        database.initialize_database()
        self.assertEqual(database.get_all_documents(), [])

    def test_add_and_get_documents(self):
        new_id = database.add_document(
            "Тестовый документ", "Тест", "2026-12-11",
            "Проверка добавления", "Новый"
        )
        self.assertEqual(new_id, 4)
        rows = database.get_all_documents()
        self.assertEqual(len(rows), 4)
        self.assertEqual(rows[-1][1], "Тестовый документ")

    def test_search_cyrillic_spaces_and_special_characters(self):
        self.assertEqual(len(database.search_documents("Договор")), 1)
        self.assertEqual(len(database.search_documents("  Договор  ")), 1)
        self.assertEqual(len(database.search_documents("№42-А")), 1)
        self.assertEqual(database.search_documents("НЕСУЩЕСТВУЮЩEE"), [])
        self.assertEqual(database.search_documents("%"), [])
        self.assertEqual(database.search_documents("_"), [])

    def test_parameterized_query_prevents_injection(self):
        title = "'); DROP TABLE documents; --"
        database.add_document(title, "Тест", "2026-12-11", "", "Новый")
        self.assertTrue(any(row[1] == title
                            for row in database.get_all_documents()))
        self.assertEqual(len(database.get_all_documents()), 4)

    def test_update_document(self):
        self.assertTrue(database.update_document(
            1, "Изменённый договор", "Договор", "2026-01-15",
            "Новое описание", "Проверен"
        ))
        self.assertEqual(database.get_all_documents()[0][1],
                         "Изменённый договор")
        self.assertFalse(database.update_document(
            999, "Нет такого", "Тест", "2026-12-11", "", "Новый"
        ))

    def test_delete_document(self):
        self.assertTrue(database.delete_document(2))
        self.assertFalse(database.delete_document(2))
        self.assertEqual(len(database.get_all_documents()), 2)

    def test_full_crud_flow(self):
        document_id = database.add_document(
            "Временный", "Тест", "2026-12-11", "Описание", "Новый"
        )
        self.assertIsNotNone(main.find_document(document_id))
        self.assertEqual(len(database.search_documents("Временный")), 1)
        self.assertTrue(database.update_document(
            document_id, "Обновлённый", "Тест", "2026-12-11",
            "Описание", "Проверен"
        ))
        self.assertEqual(main.find_document(document_id)[1], "Обновлённый")
        self.assertTrue(database.delete_document(document_id))
        self.assertIsNone(main.find_document(document_id))

    def test_data_persists_after_reopening(self):
        database.add_document(
            "Постоянный", "Договор", "2026-12-11", "Описание", "Новый"
        )
        # Каждая операция открывает и закрывает соединение заново.
        self.assertTrue(any(row[1] == "Постоянный"
                            for row in database.get_all_documents()))

    def test_connection_is_closed_and_committed(self):
        with mock.patch("database.sqlite3.connect") as connect:
            connection = mock.MagicMock()
            connect.return_value = connection
            with database.get_connection() as opened:
                self.assertIs(opened, connection)
            connection.commit.assert_called_once_with()
            connection.close.assert_called_once_with()

    def test_rollback_on_error(self):
        with mock.patch("database.sqlite3.connect") as connect:
            connection = mock.MagicMock()
            connect.return_value = connection
            with self.assertRaises(RuntimeError):
                with database.get_connection():
                    raise RuntimeError("ошибка")
            connection.rollback.assert_called_once_with()
            connection.close.assert_called_once_with()
            connection.commit.assert_not_called()

    def test_connection_error_is_propagated(self):
        error = sqlite3.OperationalError("не удалось открыть базу")
        with mock.patch("database.sqlite3.connect", side_effect=error):
            with self.assertRaises(sqlite3.OperationalError):
                with database.get_connection():
                    pass


class ValidationTests(unittest.TestCase):
    """Чистые функции проверки ввода."""

    def test_non_empty(self):
        self.assertTrue(utils.is_non_empty("  значение  "))
        self.assertFalse(utils.is_non_empty("   "))
        self.assertFalse(utils.is_non_empty(""))

    def test_date(self):
        self.assertTrue(utils.is_valid_date("2026-02-28"))
        self.assertFalse(utils.is_valid_date("2026-02-30"))
        self.assertFalse(utils.is_valid_date("2026-13-01"))
        self.assertFalse(utils.is_valid_date("11.12.2026"))
        self.assertFalse(utils.is_valid_date(""))

    def test_parse_id(self):
        self.assertEqual(utils.parse_id(" 12 "), 12)
        self.assertIsNone(utils.parse_id("abc"))
        self.assertIsNone(utils.parse_id("0"))
        self.assertIsNone(utils.parse_id("-1"))

    def test_shorten(self):
        self.assertEqual(utils.shorten("короткий", 20), "короткий")
        self.assertEqual(utils.shorten("очень длинный текст", 6), "очень…")

    def test_console_helpers_are_shared(self):
        self.assertIs(main.is_valid_date, utils.is_valid_date)
        self.assertIs(main.parse_id, utils.parse_id)
        self.assertIs(main.is_non_empty, utils.is_non_empty)


class DialogTests(unittest.TestCase):
    """Реальные диалоги добавления, редактирования и отмены."""

    @classmethod
    def setUpClass(cls):
        cls.root = _make_tk_root()
        cls.root.withdraw()

    @classmethod
    def tearDownClass(cls):
        cls.root.destroy()
        cls.root = None
        tk._default_root = None
        gc.collect()

    def setUp(self):
        self.wait_patch = mock.patch.object(
            tk.Toplevel, "wait_window", lambda *args: None
        )
        self.wait_patch.start()
        self.addCleanup(self.wait_patch.stop)

        self.error_patch = mock.patch.object(dialogs.messagebox, "showerror")
        self.mock_error = self.error_patch.start()
        self.addCleanup(self.error_patch.stop)

        self.ask_patch = mock.patch.object(dialogs.messagebox, "askyesno")
        self.mock_ask = self.ask_patch.start()
        self.addCleanup(self.ask_patch.stop)

    def _fill(self, dialog, *, title="Тест", category="Тест",
              date="2026-12-11", description="Описание", status="Новый"):
        dialog._title_entry.insert(0, title)
        dialog._category_combo.set(category)
        dialog._date_entry.insert(0, date)
        dialog._description_text.insert("1.0", description)
        dialog._status_combo.set(status)

    def test_add_dialog_saves_data(self):
        dialog = dialogs.DocumentDialog(self.root, "Добавление")
        self._fill(dialog)
        dialog._on_save()
        self.assertEqual(
            dialog.result,
            ("Тест", "Тест", "2026-12-11", "Описание", "Новый")
        )
        self.assertFalse(self.mock_error.called)
        dialog.destroy()

    def test_add_dialog_cancel(self):
        dialog = dialogs.DocumentDialog(self.root, "Добавление")
        dialog._on_cancel()
        self.assertIsNone(dialog.result)
        dialog.destroy()

    def test_add_dialog_rejects_empty_fields(self):
        dialog = dialogs.DocumentDialog(self.root, "Добавление")
        self._fill(dialog, status="")
        dialog._on_save()
        self.assertIsNone(dialog.result)
        self.mock_error.assert_called_once()
        dialog.destroy()

    def test_add_dialog_rejects_invalid_date(self):
        dialog = dialogs.DocumentDialog(self.root, "Добавление")
        self._fill(dialog, date="2026-02-30")
        dialog._on_save()
        self.assertIsNone(dialog.result)
        self.mock_error.assert_called_once()
        dialog.destroy()

    def test_edit_dialog_is_prefilled(self):
        document = (1, "Договор", "Договор", "2026-01-15",
                    "Описание", "Новый")
        dialog = dialogs.DocumentDialog(
            self.root, "Редактирование", document
        )
        self.assertEqual(dialog._title_entry.get(), "Договор")
        self.assertEqual(dialog._category_combo.get(), "Договор")
        self.assertEqual(dialog._date_entry.get(), "2026-01-15")
        self.assertEqual(
            dialog._description_text.get("1.0", "end-1c"), "Описание"
        )
        self.assertEqual(dialog._status_combo.get(), "Новый")
        dialog._on_cancel()
        dialog.destroy()

    def test_confirm_delete(self):
        document = (1, "Договор", "Договор", "2026-01-15", "", "Новый")
        self.mock_ask.return_value = True
        self.assertTrue(dialogs.confirm_delete(self.root, document))
        self.mock_ask.return_value = False
        self.assertFalse(dialogs.confirm_delete(self.root, document))

    def test_login_dialog_returns_credentials(self):
        dialog = dialogs.LoginDialog(self.root)
        dialog._username.insert(0, " admin ")
        dialog._password.insert(0, "secret")
        dialog._on_login()
        self.assertEqual(dialog.result, ("admin", "secret"))
        self.assertFalse(self.mock_error.called)
        dialog.destroy()

    def test_login_dialog_rejects_empty_fields(self):
        dialog = dialogs.LoginDialog(self.root)
        dialog._username.insert(0, "admin")
        dialog._on_login()
        self.assertIsNone(dialog.result)
        self.mock_error.assert_called_once()
        dialog.destroy()

    def test_login_dialog_cancel(self):
        dialog = dialogs.LoginDialog(self.root)
        dialog._on_cancel()
        self.assertIsNone(dialog.result)
        dialog.destroy()


class FakeAttachmentSource:
    """Подставной API-источник для проверки диалога вложений."""

    supports_attachments = True

    def __init__(self, items=None, contents=None):
        self.items = [dict(item) for item in (items or [])]
        self.contents = dict(contents or {})
        self.upload_calls = []
        self.download_calls = []
        self.delete_calls = []
        self.list_error = None
        self.next_id = max((item["id"] for item in self.items), default=0) + 1

    def list_attachments(self, document_id):
        if self.list_error is not None:
            raise self.list_error
        return [dict(item) for item in self.items
                if item["document_id"] == document_id]

    def upload_attachment(self, document_id, file_path):
        self.upload_calls.append((document_id, file_path))
        with open(file_path, "rb") as source:
            content = source.read()
        item = {
            "id": self.next_id,
            "document_id": document_id,
            "filename": os.path.basename(file_path),
            "content_type": "text/plain",
            "size_bytes": len(content),
            "sha256": "fake",
            "uploaded_by": "editor1",
            "uploaded_at": "2026-12-23T10:00:00Z",
        }
        self.items.append(item)
        self.contents[self.next_id] = content
        self.next_id += 1
        return dict(item)

    def download_attachment(self, document_id, attachment_id):
        self.download_calls.append((document_id, attachment_id))
        if attachment_id not in self.contents:
            raise RuntimeError("Вложение не найдено")
        return self.contents[attachment_id]

    def delete_attachment(self, document_id, attachment_id):
        self.delete_calls.append((document_id, attachment_id))
        self.items = [item for item in self.items
                      if item["id"] != attachment_id]
        self.contents.pop(attachment_id, None)


class AttachmentDialogTests(unittest.TestCase):
    """Диалог вложений: список, загрузка, скачивание, удаление и роли."""

    @classmethod
    def setUpClass(cls):
        cls.root = _make_tk_root()
        cls.root.withdraw()

    @classmethod
    def tearDownClass(cls):
        cls.root.destroy()
        cls.root = None
        tk._default_root = None
        gc.collect()

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        patches = [
            mock.patch.object(tk.Toplevel, "wait_window", lambda *args: None),
            mock.patch.object(dialogs.messagebox, "showerror"),
            mock.patch.object(dialogs.messagebox, "showinfo"),
            mock.patch.object(dialogs.messagebox, "askyesno"),
            mock.patch.object(dialogs.filedialog, "askopenfilename"),
            mock.patch.object(dialogs.filedialog, "asksaveasfilename"),
        ]
        mocks = [patcher.start() for patcher in patches]
        for patcher in patches:
            self.addCleanup(patcher.stop)
        (self.mock_error, self.mock_info, self.mock_ask,
         self.mock_open, self.mock_save) = mocks[1:]
        self.document = (1, "Договор №42-А", "Договор", "2026-01-15", "", "Новый")
        self.items = [
            {
                "id": 1, "document_id": 1, "filename": "Договор.pdf",
                "content_type": "application/pdf", "size_bytes": 2048,
                "sha256": "a", "uploaded_by": "admin",
                "uploaded_at": "2026-12-23T10:00:00Z",
            },
            {
                "id": 2, "document_id": 1, "filename": "Смета.xlsx",
                "content_type": "application/vnd.ms-excel", "size_bytes": 512,
                "sha256": "b", "uploaded_by": "editor1",
                "uploaded_at": "2026-12-23T11:30:00Z",
            },
        ]

    def _make_dialog(self, source, *, can_write=True):
        dialog = dialogs.AttachmentsDialog(
            self.root, source, self.document, can_write=can_write
        )
        self.addCleanup(dialog.destroy)
        return dialog

    def test_dialog_lists_attachments_and_viewer_controls_are_disabled(self):
        source = FakeAttachmentSource(self.items, {1: b"pdf", 2: b"xlsx"})
        dialog = self._make_dialog(source, can_write=False)
        rows = dialog.tree.get_children()
        self.assertEqual(len(rows), 2)
        first = dialog.tree.item("1")["values"]
        self.assertEqual(first[1], "Договор.pdf")
        self.assertEqual(first[2], "2.0 КБ")
        self.assertEqual(first[4], "admin")
        self.assertEqual(str(dialog.upload_button["state"]), "disabled")
        self.assertEqual(str(dialog.delete_button["state"]), "disabled")
        self.assertEqual(str(dialog.download_button["state"]), "normal")
        self.assertIn("Вложений: 2", dialog.status_var.get())

        # Даже прямой вызов методов не обходит ограничение роли.
        dialog._upload()
        dialog.tree.selection_set("1")
        dialog._delete()
        self.assertEqual(source.upload_calls, [])
        self.assertEqual(source.delete_calls, [])
        self.mock_ask.assert_not_called()

    def test_upload_through_dialog_updates_list(self):
        source = FakeAttachmentSource()
        dialog = self._make_dialog(source)
        file_path = os.path.join(self.temp_dir.name, "Отчёт.txt")
        with open(file_path, "wb") as target:
            target.write(b"hello attachment")
        self.mock_open.return_value = file_path

        dialog._upload()

        self.assertEqual(source.upload_calls, [(1, file_path)])
        rows = dialog.tree.get_children()
        self.assertEqual(len(rows), 1)
        self.assertEqual(dialog.tree.item(rows[0])["values"][1], "Отчёт.txt")
        self.assertEqual(dialog.tree.selection(), (rows[0],))
        self.assertIn("загружен", dialog.status_var.get())
        self.mock_error.assert_not_called()

    def test_upload_rejects_disallowed_extension_before_api_call(self):
        source = FakeAttachmentSource()
        dialog = self._make_dialog(source)
        file_path = os.path.join(self.temp_dir.name, "virus.exe")
        with open(file_path, "wb") as target:
            target.write(b"bad")
        self.mock_open.return_value = file_path

        dialog._upload()

        self.assertEqual(source.upload_calls, [])
        self.assertEqual(len(source.items), 0)
        self.mock_error.assert_called_once()

    def test_upload_cancel_and_empty_file_do_not_call_api(self):
        source = FakeAttachmentSource()
        dialog = self._make_dialog(source)
        self.mock_open.return_value = ""
        dialog._upload()
        self.assertEqual(source.upload_calls, [])

        empty_path = os.path.join(self.temp_dir.name, "empty.pdf")
        with open(empty_path, "wb"):
            pass
        self.mock_open.return_value = empty_path
        dialog._upload()
        self.assertEqual(source.upload_calls, [])
        self.assertEqual(self.mock_error.call_count, 1)

    def test_download_writes_selected_attachment(self):
        source = FakeAttachmentSource(self.items, {1: b"pdf-content"})
        dialog = self._make_dialog(source)
        dialog.tree.selection_set("1")
        target_path = os.path.join(self.temp_dir.name, "saved.pdf")
        self.mock_save.return_value = target_path

        dialog._download()

        self.assertEqual(source.download_calls, [(1, 1)])
        with open(target_path, "rb") as saved:
            self.assertEqual(saved.read(), b"pdf-content")
        self.assertIn("сохранён", dialog.status_var.get())
        self.mock_error.assert_not_called()

    def test_download_requires_selection_and_handles_cancel(self):
        source = FakeAttachmentSource(self.items, {1: b"pdf-content"})
        dialog = self._make_dialog(source)
        dialog._download()
        self.mock_info.assert_called_once()
        self.mock_save.assert_not_called()

        dialog.tree.selection_set("1")
        self.mock_save.return_value = ""
        dialog._download()
        self.assertEqual(source.download_calls, [])

    def test_delete_with_confirmation_removes_attachment(self):
        source = FakeAttachmentSource(self.items, {1: b"pdf"})
        dialog = self._make_dialog(source)
        dialog.tree.selection_set("1")
        self.mock_ask.return_value = False
        dialog._delete()
        self.assertEqual(source.delete_calls, [])
        self.assertEqual(len(source.items), 2)

        self.mock_ask.return_value = True
        dialog._delete()
        self.assertEqual(source.delete_calls, [(1, 1)])
        self.assertEqual([item["id"] for item in source.items], [2])
        self.assertEqual(len(dialog.tree.get_children()), 1)
        self.assertIn("удалено", dialog.status_var.get())
        self.assertIn("Вложений: 1", dialog.status_var.get())

    def test_list_error_is_shown_and_dialog_stays_usable(self):
        source = FakeAttachmentSource(self.items)
        source.list_error = RuntimeError("API недоступен")
        dialog = self._make_dialog(source)
        self.mock_error.assert_called_once()
        self.assertEqual(dialog.tree.get_children(), ())
        self.assertFalse(dialog._items)

    def test_download_error_is_reported_without_writing_file(self):
        source = FakeAttachmentSource(self.items, {})  # файла нет в fake-хранилище
        dialog = self._make_dialog(source)
        dialog.tree.selection_set("1")
        target_path = os.path.join(self.temp_dir.name, "never.pdf")
        self.mock_save.return_value = target_path
        dialog._download()
        self.mock_error.assert_called_once()
        self.assertFalse(os.path.exists(target_path))


class GuiTests(unittest.TestCase):
    """Логика главного окна на временной базе."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_name = database.DB_NAME
        database.DB_NAME = os.path.join(self.temp_dir.name, "gui_test.db")
        self.app = _make_gui_app()
        self.app.withdraw()

        for name in ("showinfo", "showerror", "showwarning"):
            patcher = mock.patch.object(gui.messagebox, name)
            setattr(self, f"mock_{name}", patcher.start())
            self.addCleanup(patcher.stop)

        for name in ("show_add_dialog", "show_edit_dialog", "confirm_delete"):
            patcher = mock.patch.object(dialogs, name)
            setattr(self, f"mock_{name}", patcher.start())
            self.addCleanup(patcher.stop)

    def tearDown(self):
        self.app.destroy()
        self.app = None
        tk._default_root = None
        gc.collect()
        database.DB_NAME = self.original_db_name
        self.temp_dir.cleanup()

    def test_initial_table(self):
        self.assertEqual(len(self.app.tree.get_children()), 3)
        self.assertIn("Записей: 3", self.app.status_var.get())

    def test_add_edit_search_delete_flow(self):
        self.mock_show_add_dialog.return_value = (
            "Новый документ", "Тест", "2026-12-11", "Описание", "Новый"
        )
        self.app.add_document()
        self.assertEqual(len(self.app.tree.get_children()), 4)

        self.app._select(4)
        self.mock_show_edit_dialog.return_value = (
            "Изменённый документ", "Тест", "2026-12-11",
            "Описание", "Проверен"
        )
        self.app.edit_document()
        self.assertEqual(
            self.app.tree.item("4")["values"][1], "Изменённый документ"
        )

        self.app.search_var.set("Изменённый")
        self.app.search()
        self.assertEqual(len(self.app.tree.get_children()), 1)
        self.assertIn("Найдено документов: 1", self.app.status_var.get())

        self.app.clear_search()
        self.assertEqual(len(self.app.tree.get_children()), 4)

        self.app._select(4)
        self.mock_confirm_delete.return_value = True
        self.app.delete_document()
        self.assertEqual(len(self.app.tree.get_children()), 3)

    def test_cancel_operations(self):
        self.mock_show_add_dialog.return_value = None
        self.app.add_document()
        self.assertEqual(len(self.app.tree.get_children()), 3)
        self.mock_confirm_delete.return_value = False
        self.app._select(1)
        self.app.delete_document()
        self.assertEqual(len(self.app.tree.get_children()), 3)

    def test_no_selection_shows_message(self):
        self.app.edit_document()
        self.mock_showinfo.assert_called_once()
        self.mock_show_edit_dialog.assert_not_called()

    def test_empty_database(self):
        for row in database.get_all_documents():
            database.delete_document(row[0])
        self.app.refresh()
        self.assertEqual(len(self.app.tree.get_children()), 0)
        self.assertIn("Записей: 0", self.app.status_var.get())
        self.app.search_var.set("Договор")
        self.app.search()
        self.assertEqual(len(self.app.tree.get_children()), 0)

    def test_failed_edit_does_not_report_success(self):
        self.app._select(1)
        self.mock_show_edit_dialog.return_value = (
            "Новое название", "Тест", "2026-12-11", "", "Новый"
        )
        with mock.patch.object(database, "update_document", return_value=False):
            self.app.edit_document()
        self.mock_showwarning.assert_called_once()
        self.assertNotIn("изменён", self.app.status_var.get())

    def test_failed_delete_does_not_report_success(self):
        self.app._select(1)
        self.mock_confirm_delete.return_value = True
        with mock.patch.object(database, "delete_document", return_value=False):
            self.app.delete_document()
        self.mock_showwarning.assert_called_once()
        self.assertNotIn("удалён", self.app.status_var.get())

    def test_long_description_is_truncated(self):
        long_text = "О" * 120
        database.add_document("Длинный", "Тест", "2026-12-11",
                              long_text, "Новый")
        self.app.refresh()
        value = self.app.tree.item("4")["values"][4]
        self.assertLessEqual(len(value), gui.DESCRIPTION_LIMIT)
        self.assertTrue(value.endswith("…"))

    def test_attachments_button_is_disabled_in_local_mode(self):
        self.assertEqual(str(self.app._attachments_button["state"]), "disabled")
        self.app._select(1)
        with mock.patch.object(dialogs, "show_attachments_dialog") as show:
            self.app.open_attachments()
        show.assert_not_called()
        self.mock_showinfo.assert_called_once()
        self.assertIn("REST API", self.mock_showinfo.call_args[0][1])


class FakeApiSource:
    """Подставной API-источник для проверки входа и ролей в GUI/консоли."""

    supports_attachments = True

    def __init__(self, user, password="secret"):
        self.user = user
        self.password = password
        self.initialize_calls = 0
        self.login_calls = []
        self.logout_calls = 0

    def initialize(self):
        self.initialize_calls += 1

    def login(self, username, password):
        self.login_calls.append((username, password))
        if password != self.password:
            raise RuntimeError("Неверный логин или пароль")
        return self.user

    def logout(self):
        self.logout_calls += 1

    def current_user(self):
        return self.user

    def get_all_documents(self):
        return []

    def search_documents(self, keyword):
        return []


class GuiAuthTests(unittest.TestCase):
    """Окно входа, выход и ограничение операций по ролям в Desktop."""

    def setUp(self):
        self.error_patch = mock.patch.object(gui.messagebox, "showerror")
        self.mock_error = self.error_patch.start()
        self.addCleanup(self.error_patch.stop)
        self.question_patch = mock.patch.object(gui.messagebox, "askyesno")
        self.mock_question = self.question_patch.start()
        self.addCleanup(self.question_patch.stop)

    def _make_app(self, user, password="secret"):
        source = FakeApiSource(user, password=password)
        with mock.patch.object(
            dialogs, "show_login_dialog", return_value=(user["username"], password)
        ):
            app = _make_gui_app(source)
        self.addCleanup(self._safe_destroy, app)
        app.withdraw()
        return app, source

    @staticmethod
    def _safe_destroy(app):
        try:
            app.destroy()
        except tk.TclError:
            pass
        tk._default_root = None
        gc.collect()

    def test_viewer_login_disables_write_operations(self):
        app, source = self._make_app(
            {"id": 3, "username": "viewer1", "role": "viewer"}
        )
        self.assertTrue(app.authenticated)
        self.assertEqual(source.login_calls, [("viewer1", "secret")])
        self.assertIn("viewer1", app.user_var.get())
        self.assertIn("viewer", app.user_var.get())
        for button in (app._add_button, app._edit_button, app._delete_button):
            self.assertEqual(str(button["state"]), "disabled")

        with mock.patch.object(dialogs, "show_add_dialog") as show_add, \
             mock.patch.object(dialogs, "show_edit_dialog") as show_edit, \
             mock.patch.object(dialogs, "confirm_delete") as confirm:
            app.add_document()
            app.edit_document()
            app.delete_document()
        show_add.assert_not_called()
        show_edit.assert_not_called()
        confirm.assert_not_called()

    def test_editor_login_allows_write_operations(self):
        app, _ = self._make_app(
            {"id": 2, "username": "editor1", "role": "editor"}
        )
        self.assertTrue(app.authenticated)
        for button in (app._add_button, app._edit_button, app._delete_button):
            self.assertEqual(str(button["state"]), "normal")

    def test_cancelled_login_keeps_app_unauthenticated(self):
        source = FakeApiSource({"id": 1, "username": "admin", "role": "admin"})
        with mock.patch.object(dialogs, "show_login_dialog", return_value=None):
            app = _make_gui_app(source)
        self.addCleanup(self._safe_destroy, app)
        self.assertFalse(app.authenticated)
        self.assertEqual(app.current_user, {})
        self.assertEqual(source.login_calls, [])

    def test_failed_login_shows_error_and_allows_retry(self):
        source = FakeApiSource({"id": 1, "username": "admin", "role": "admin"})
        messages = []

        def dialog(parent, message=None):
            messages.append(message)
            return ("admin", "secret") if len(messages) == 2 else ("admin", "wrong")

        with mock.patch.object(dialogs, "show_login_dialog", side_effect=dialog):
            app = _make_gui_app(source)
        self.addCleanup(self._safe_destroy, app)
        app.withdraw()
        self.assertTrue(app.authenticated)
        self.assertEqual(len(source.login_calls), 2)
        self.assertIsNone(messages[0])
        self.assertIn("Ошибка входа", messages[1])

    def test_logout_revokes_session_and_closes_on_confirm(self):
        app, source = self._make_app(
            {"id": 2, "username": "editor1", "role": "editor"}
        )
        self.mock_question.return_value = True
        app.logout()
        self.assertEqual(source.logout_calls, 1)
        self.assertFalse(app.authenticated)

    def test_logout_can_be_cancelled(self):
        app, source = self._make_app(
            {"id": 2, "username": "editor1", "role": "editor"}
        )
        self.mock_question.return_value = False
        app.logout()
        self.assertEqual(source.logout_calls, 0)
        self.assertTrue(app.authenticated)

    def test_attachments_button_is_enabled_for_api_and_role_is_passed(self):
        document = (1, "Договор №42-А", "Договор", "2026-01-15", "", "Новый")
        for role, expected_can_write in (("viewer", False), ("editor", True)):
            app, source = self._make_app(
                {"id": 2, "username": f"{role}1", "role": role}
            )
            try:
                self.assertEqual(
                    str(app._attachments_button["state"]), "normal"
                )
                with mock.patch.object(
                    app, "_selected_document", return_value=document
                ), mock.patch.object(
                    dialogs, "show_attachments_dialog"
                ) as show:
                    app.open_attachments()
                show.assert_called_once_with(
                    app, source, document, can_write=expected_can_write
                )
            finally:
                # Освобождаем Tk до создания следующего корня (важно для pytest).
                self._safe_destroy(app)


class ConsoleTests(unittest.TestCase):
    """Консольные сценарии и запуск приложения."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_name = database.DB_NAME
        database.DB_NAME = os.path.join(self.temp_dir.name, "cli_test.db")
        database.initialize_database()

    def tearDown(self):
        database.DB_NAME = self.original_db_name
        main.ACTIVE_SOURCE = None
        self.temp_dir.cleanup()

    def test_add_cancel_and_invalid_date_then_valid(self):
        answers = iter([
            "Тест", "Тест", "2026-02-30", "2026-12-11", "", "Новый",
        ])
        with mock.patch.object(builtins, "input", side_effect=lambda _: next(answers)):
            with redirect_stdout(io.StringIO()):
                main.add_new_document()
        self.assertEqual(len(database.get_all_documents()), 4)

    def test_edit_without_changes_keeps_values(self):
        answers = iter(["1", "", "", "", "", ""])
        with mock.patch.object(builtins, "input", side_effect=lambda _: next(answers)):
            with redirect_stdout(io.StringIO()):
                main.edit_document()
        self.assertEqual(database.get_all_documents()[0][1], "Договор №42-А")

    def test_edit_cancel_stops_operation(self):
        answers = iter(["1", "0"])
        with mock.patch.object(builtins, "input", side_effect=lambda _: next(answers)):
            with redirect_stdout(io.StringIO()) as output:
                main.edit_document()
        self.assertEqual(database.get_all_documents()[0][1], "Договор №42-А")
        self.assertIn("Операция отменена", output.getvalue())

    def test_edit_cancel_on_last_field_stops_operation(self):
        answers = iter(["1", "", "", "", "", "0"])
        with mock.patch.object(builtins, "input", side_effect=lambda _: next(answers)):
            with redirect_stdout(io.StringIO()) as output:
                main.edit_document()
        self.assertEqual(database.get_all_documents()[0][1], "Договор №42-А")
        self.assertIn("Операция отменена", output.getvalue())

    def test_delete_rejected_by_user(self):
        answers = iter(["1", "нет"])
        with mock.patch.object(builtins, "input", side_effect=lambda _: next(answers)):
            with redirect_stdout(io.StringIO()):
                main.delete_document()
        self.assertEqual(len(database.get_all_documents()), 3)

    def test_search_without_keyword(self):
        with mock.patch.object(builtins, "input", return_value="   "):
            with redirect_stdout(io.StringIO()):
                main.search_documents()

    def test_mode_dispatch(self):
        with mock.patch.object(sys, "argv", ["main.py"]), \
             mock.patch.object(gui, "run_gui") as run_gui:
            main.main()
        run_gui.assert_called_once()
        self.assertIsInstance(run_gui.call_args.args[0],
                              main.ApiDataSource)

        with mock.patch.object(sys, "argv", ["main.py", "--console"]), \
             mock.patch.object(main, "run_console") as run_console:
            main.main()
        run_console.assert_called_once()
        self.assertIsInstance(run_console.call_args.args[0],
                              main.ApiDataSource)

    def test_viewer_cannot_use_write_items_in_console(self):
        class ViewerSource(FakeApiSource):
            def add_document(self, *data):
                raise AssertionError("Операция записи не должна вызываться")

            def update_document(self, *data):
                raise AssertionError("Операция записи не должна вызываться")

            def delete_document(self, *data):
                raise AssertionError("Операция записи не должна вызываться")

        source = ViewerSource({"id": 3, "username": "viewer1", "role": "viewer"})
        # Пункты 1/3/4 — запись (запрещены), пункт 2 — поиск с пустым словом.
        answers = iter(["1", "3", "4", "2", "", "0"])
        with mock.patch.object(builtins, "input", side_effect=lambda _: next(answers)):
            with redirect_stdout(io.StringIO()) as output:
                main.run_console(source=source)
        text = output.getvalue()
        self.assertEqual(text.count("Недостаточно прав для этой операции."), 3)
        self.assertIn("Ключевое слово не может быть пустым", text)


class DatabasePathTests(unittest.TestCase):
    """Путь к базе не зависит от текущей рабочей директории."""

    def test_database_path_is_absolute_and_next_to_module(self):
        self.assertTrue(os.path.isabs(database.DB_NAME))
        self.assertEqual(os.path.basename(database.DB_NAME), "documents.db")
        self.assertEqual(
            os.path.dirname(database.DB_NAME),
            os.path.dirname(os.path.abspath(database.__file__)),
        )


class TableOutputTests(unittest.TestCase):
    """Форматирование консольной таблицы."""

    def test_table_output(self):
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            main.print_documents([])
            main.print_documents([
                (1, "Договор", "Договор", "2026-01-15", "Описание", "Новый")
            ])
        output = buffer.getvalue()
        self.assertIn("Название", output)
        self.assertIn("Договор", output)
        self.assertIn("Записей не найдено", output)


if __name__ == "__main__":
    unittest.main(verbosity=2)
