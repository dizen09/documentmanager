from collections import Counter
from html.parser import HTMLParser
from pathlib import Path

from fastapi.testclient import TestClient

from backend.api import create_app

WEB_DIR = Path(__file__).resolve().parent.parent / "web"


class IdCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.ids: list[str] = []

    def handle_starttag(self, tag, attrs) -> None:
        for name, value in attrs:
            if name == "id" and value:
                self.ids.append(value)


def test_web_homepage_is_served_from_api(tmp_path: Path) -> None:
    app = create_app(tmp_path / "web-test.db")
    with TestClient(app) as client:
        response = client.get("/")
    assert response.status_code == 200
    assert "DocumentManager" in response.text
    assert 'id="documents-body"' in response.text


def test_web_static_assets_are_served(tmp_path: Path) -> None:
    app = create_app(tmp_path / "web-test.db")
    with TestClient(app) as client:
        css = client.get("/css/style.css")
        js = client.get("/js/api.js")
    assert css.status_code == 200
    assert "documents-panel" in css.text
    assert js.status_code == 200
    assert "DocumentApi" in js.text


def test_web_has_login_users_management_and_logout_ui(tmp_path: Path) -> None:
    app = create_app(tmp_path / "web-test.db")
    with TestClient(app) as client:
        html = client.get("/").text
    for marker in (
        'id="login-screen"',
        'id="login-form"',
        'id="login-username"',
        'id="login-password"',
        'id="logout-button"',
        'id="user-name"',
        'id="users-view"',
        'id="users-body"',
        'id="user-dialog"',
        'id="attachments-list"',
        'id="attachments-count"',
        'id="attachment-file"',
        'id="attachment-upload-button"',
        'id="attachment-error"',
    ):
        assert marker in html


def test_web_uses_cookie_session_not_local_storage(tmp_path: Path) -> None:
    app = create_app(tmp_path / "web-test.db")
    with TestClient(app) as client:
        api_js = client.get("/js/api.js").text
        app_js = client.get("/js/app.js").text
    assert "credentials: 'same-origin'" in api_js
    assert "/api/v1/auth/login" in api_js
    assert "/api/v1/auth/logout" in api_js
    assert "/api/v1/users" in api_js
    assert "localStorage" not in api_js
    assert "localStorage" not in app_js
    assert "sessionStorage" not in api_js
    assert "sessionStorage" not in app_js
    assert "DocumentApi.login" in app_js
    assert "DocumentApi.logout" in app_js


def test_web_has_attachment_stage5_ui_and_api_calls(tmp_path: Path) -> None:
    app = create_app(tmp_path / "web-test.db")
    with TestClient(app) as client:
        api_js = client.get("/js/api.js").text
        app_js = client.get("/js/app.js").text
        css = client.get("/css/style.css").text
    for marker in (
        "listAttachments",
        "uploadAttachment",
        "deleteAttachment",
        "attachmentDownloadUrl",
        "/attachments",
        "credentials: 'same-origin'",
    ):
        assert marker in api_js
    for marker in (
        "loadAttachments",
        "renderAttachments",
        "uploadAttachment",
        "deleteAttachment",
        "ALLOWED_ATTACHMENT_EXTENSIONS",
        "attachment-file",
    ):
        assert marker in app_js
    # Web-клиент не хранит токен/сессию в localStorage или sessionStorage.
    assert "localStorage" not in api_js
    assert "localStorage" not in app_js
    assert "sessionStorage" not in api_js
    assert "sessionStorage" not in app_js
    assert ".attachments-section" in css
    assert ".attachment-download" in css


def test_web_has_no_duplicate_element_ids(tmp_path: Path) -> None:
    app = create_app(tmp_path / "web-test.db")
    with TestClient(app) as client:
        html = client.get("/").text
    collector = IdCollector()
    collector.feed(html)
    duplicates = [item for item, amount in Counter(collector.ids).items() if amount > 1]
    assert duplicates == []
    assert "user-role-select" in collector.ids
    assert "user-role" in collector.ids  # отображение роли в верхней панели


def test_web_uses_stats_endpoint_and_race_guards(tmp_path: Path) -> None:
    app = create_app(tmp_path / "web-test.db")
    with TestClient(app) as client:
        api_js = client.get("/js/api.js").text
        app_js = client.get("/js/app.js").text
    assert "/api/v1/documents/stats" in api_js
    assert "stats: () => request('/api/v1/documents/stats')" in api_js
    assert "DocumentApi.stats()" in app_js
    # Сводка больше не выкачивает все документы постранично.
    assert "DocumentApi.list({ limit: 200" not in app_js
    assert "while (true)" not in app_js
    # Защита от устаревших ответов и смены сессии.
    assert "sessionGeneration" in app_js
    assert "beginRequest('documents')" in app_js
    assert "beginRequest('summary')" in app_js
    assert "beginRequest('details')" in app_js
    assert "beginRequest('attachments')" in app_js
    assert "beginRequest('users')" in app_js
    assert "isCurrentRequest(ticket)" in app_js


def test_web_has_mobile_adaptation(tmp_path: Path) -> None:
    app = create_app(tmp_path / "web-test.db")
    with TestClient(app) as client:
        html = client.get("/").text
        mobile_css_response = client.get("/css/mobile.css")
        app_js = client.get("/js/app.js").text
        prefs_js = client.get("/js/prefs.js").text
    assert mobile_css_response.status_code == 200
    mobile_css = mobile_css_response.text

    # Мобильная разметка: безопасные зоны экрана, выдвижное меню и нижняя навигация.
    assert "viewport-fit=cover" in html
    assert html.index("/css/theme.css") < html.index("/css/mobile.css")
    assert 'id="sidebar-close"' in html
    assert 'id="mobile-nav"' in html
    assert 'id="mobile-more"' in html
    assert 'id="mobile-approvals-badge"' in html
    for target in ('data-mobile-nav="dashboard"', 'data-mobile-nav="documents"',
                   'data-mobile-nav="incoming outgoing"', 'data-mobile-nav="approvals"'):
        assert target in html

    # Стили: нижняя навигация, карточки таблиц, полноэкранные диалоги, крупные цели.
    for marker in (
        "@media (max-width: 900px)",
        "@media (max-width: 760px)",
        ".mobile-nav",
        "env(safe-area-inset-bottom",
        "100dvh",
        "content: attr(data-label)",
        "font-size: 16px !important",
    ):
        assert marker in mobile_css

    # Скрипты: управление меню, активная вкладка, подписи ячеек и их переводы.
    for marker in ("setSidebarOpen", "decorateTables", "data-mobile-nav",
                   "#mobile-approvals-badge", "data-label"):
        assert marker in app_js
    for marker in ("Все разделы|Барлық бөлімдер|All sections",
                   "Ещё|Тағы|More",
                   "Закрыть меню|Мәзірді жабу|Close menu",
                   "data-label"):
        assert marker in prefs_js
