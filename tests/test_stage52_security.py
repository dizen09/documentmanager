"""Stage 5.2: limiter, trusted proxies, CSRF/Origin, deletion errors."""

import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import date
from unittest import mock

import pytest
from fastapi.testclient import TestClient

import backend.api as api_module
from backend import attachment_repository, attachments, http_security, repository
from backend.api import create_app
from backend.auth_repository import create_user
from backend.login_throttle import (
    LoginRateLimiter,
    MAX_ENTRIES,
    MAX_FAILED_ATTEMPTS,
    WINDOW_SECONDS,
    make_key,
)

ADMIN_PASSWORD = "Admin-pass-123"


@pytest.fixture(autouse=True)
def clean_security_env(monkeypatch):
    monkeypatch.delenv("DOCUMENT_MANAGER_PUBLIC_ORIGIN", raising=False)
    monkeypatch.delenv("DOCUMENT_MANAGER_TRUSTED_PROXIES", raising=False)
    monkeypatch.delenv("RENDER_EXTERNAL_URL", raising=False)


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def sample_document(**overrides):
    data = {
        "title": "Договор №42-А",
        "category": "Договор",
        "date": date.today().isoformat(),
        "description": "Тестовый документ",
        "status": "Новый",
    }
    data.update(overrides)
    return data


def make_app(tmp_path, name="stage52.db", *, admin=True):
    db_path = tmp_path / name
    if admin:
        create_user(db_path, "admin", ADMIN_PASSWORD, "admin")
    storage = tmp_path / "storage"
    app = create_app(db_path, storage_path=storage)
    return app, db_path, storage


def login(client, username, password):
    return client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": password},
    )


def token_for(client, username= "admin", password=ADMIN_PASSWORD):
    response = login(client, username, password)
    assert response.status_code == 200, response.text
    return response.json()["token"]


def stored_files(storage):
    if not storage.exists():
        return []
    return sorted(path for path in storage.iterdir() if path.is_file())


# ---------------------------------------------------------------------------
# 1. Rate limiter: атомарное резервирование, границы памяти, очистка
# ---------------------------------------------------------------------------


def test_limiter_acquire_is_atomic_under_parallel_attempts():
    limiter = LoginRateLimiter(max_attempts=5)
    workers = 24
    barrier = threading.Barrier(workers)
    results: list[int] = []
    results_lock = threading.Lock()

    def attempt():
        barrier.wait()
        value = limiter.acquire("admin|203.0.113.5")
        with results_lock:
            results.append(value)

    threads = [threading.Thread(target=attempt) for _ in range(workers)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len(results) == workers
    assert results.count(0) == 5
    assert all(value > 0 for value in results if value != 0)
    # Ровно пять резервирований; шестое и последующие отклоняются.
    for _ in range(3):
        assert limiter.acquire("admin|203.0.113.5") > 0


def test_limiter_retry_after_is_read_only_and_reset_releases_block():
    limiter = LoginRateLimiter(max_attempts=2, window_seconds=900)
    key = make_key("  Admin ", " 203.0.113.5 ")  # lower-case/trim
    for _ in range(4):
        assert limiter.retry_after(key) == 0  # не резервирует попытку
    assert limiter.acquire(key) == 0
    assert limiter.acquire(key) == 0
    assert limiter.acquire(key) > 0
    assert limiter.retry_after(key) > 0
    limiter.reset(key)
    assert limiter.retry_after(key) == 0
    assert limiter.acquire(key) == 0


def test_limiter_purges_expired_entries_when_full_and_refuses_new_keys():
    now = [1000.0]
    # purge_interval огромный: очистка возможна только по переполнению.
    limiter = LoginRateLimiter(
        max_attempts=5,
        window_seconds=900,
        max_entries=3,
        clock=lambda: now[0],
        purge_interval=10**9,
    )
    for key in ("a", "b", "c"):
        assert limiter.acquire(key) == 0
    assert limiter.size == 3
    # Новый ключ при полном хранилище получает отказ, активные не вытесняются.
    refused = limiter.acquire("d")
    assert refused > 0
    assert limiter.size == 3
    assert limiter.retry_after("d") == 0  # ключ не был добавлен
    # Уже отслеживаемый ключ продолжает учитываться.
    for _ in range(4):
        assert limiter.acquire("a") == 0
    assert limiter.acquire("a") > 0
    # Все старые записи истекли: переполненное хранилище очищается, новый ключ принят.
    now[0] += 900 + 1
    assert limiter.acquire("d") == 0
    assert limiter.size == 1


def test_limiter_default_limits_and_global_purge_by_time():
    assert MAX_FAILED_ATTEMPTS == 5
    assert WINDOW_SECONDS == 15 * 60
    assert MAX_ENTRIES == 10_000
    now = [100.0]
    limiter = LoginRateLimiter(
        max_entries=3, clock=lambda: now[0], purge_interval=30
    )
    for index in range(3):
        assert limiter.acquire(f"k{index}") == 0
    assert limiter.acquire("new") > 0
    # Прошло окно + интервал очистки: устаревшие записи удаляются глобально.
    now[0] += 900 + 31
    assert limiter.acquire("new") == 0
    assert limiter.size == 1
    limiter.clear()
    assert limiter.size == 0


def test_limiter_rejects_invalid_constructor_values():
    with pytest.raises(ValueError):
        LoginRateLimiter(max_attempts=0)
    with pytest.raises(ValueError):
        LoginRateLimiter(max_entries=0)


def test_parallel_api_login_attempts_cannot_exceed_limit(tmp_path, monkeypatch):
    app, _, _ = make_app(tmp_path, "parallel_login.db")
    calls: list[str] = []
    calls_lock = threading.Lock()
    real_authenticate = api_module.authenticate

    def slow_authenticate(*args, **kwargs):
        with calls_lock:
            calls.append("call")
        time.sleep(0.05)
        return real_authenticate(*args, **kwargs)

    monkeypatch.setattr(api_module, "authenticate", slow_authenticate)
    with TestClient(app) as client:
        barrier = threading.Barrier(10)

        def attempt(_):
            barrier.wait()
            return client.post(
                "/api/v1/auth/login",
                json={"username": "admin", "password": "wrong-password"},
            )

        with ThreadPoolExecutor(max_workers=10) as pool:
            responses = list(pool.map(attempt, range(10)))

    statuses = sorted(response.status_code for response in responses)
    assert statuses == [401] * 5 + [429] * 5
    # Пароль проверялся только для пяти зарезервированных попыток.
    assert len(calls) == 5
    for response in responses:
        if response.status_code == 429:
            assert int(response.headers["retry-after"]) > 0
            assert "token" not in response.json()


def test_successful_login_resets_its_own_reserved_attempt_and_failures(tmp_path):
    app, _, _ = make_app(tmp_path, "reset_login.db")
    now = [1000.0]
    app.state.login_limiter = LoginRateLimiter(clock=lambda: now[0])
    with TestClient(app) as client:
        for _ in range(MAX_FAILED_ATTEMPTS - 1):
            assert login(client, "admin", "wrong-password").status_code == 401
        # Пятая (успешная) попытка резервируется, затем сбрасывает счётчик.
        assert login(client, "admin", ADMIN_PASSWORD).status_code == 200
        # Счётчик сброшен полностью: снова доступны ровно 5 неудачных попыток.
        for _ in range(MAX_FAILED_ATTEMPTS):
            assert login(client, "admin", "wrong-password").status_code == 401
        blocked = login(client, "admin", ADMIN_PASSWORD)
        assert blocked.status_code == 429
        assert int(blocked.headers["retry-after"]) <= WINDOW_SECONDS
        # После окна успешный вход снова проходит.
        now[0] += WINDOW_SECONDS + 1
        assert login(client, "admin", ADMIN_PASSWORD).status_code == 200


# ---------------------------------------------------------------------------
# 2. IP клиента и forwarded-заголовки
# ---------------------------------------------------------------------------


TRUSTED = http_security.load_trusted_proxies("10.0.0.0/8, 127.0.0.1")


def test_client_ip_ignores_forwarded_headers_from_untrusted_peer():
    assert http_security.resolve_client_ip(
        "203.0.113.9", ["1.2.3.4"], TRUSTED
    ) == "203.0.113.9"
    # Не-IP peer (unix-socket/тестовый клиент) тоже не даёт доверия заголовкам.
    assert http_security.resolve_client_ip(
        "testclient", ["1.2.3.4"], TRUSTED
    ) == "testclient"
    assert http_security.resolve_client_ip(
        "203.0.113.9", ["1.2.3.4"], ()
    ) == "203.0.113.9"


def test_client_ip_walks_forwarded_chain_from_the_right():
    assert http_security.resolve_client_ip(
        "127.0.0.1", ["198.51.100.7"], TRUSTED
    ) == "198.51.100.7"
    # Подделанный клиентом левый адрес игнорируется: доверенный прокси
    # дописал справа реальный адрес клиента.
    assert http_security.resolve_client_ip(
        "127.0.0.1", ["6.6.6.6, 198.51.100.7"], TRUSTED
    ) == "198.51.100.7"
    assert http_security.resolve_client_ip(
        "10.0.0.5", ["6.6.6.6, 198.51.100.7, 10.0.0.2"], TRUSTED
    ) == "198.51.100.7"
    # Все цепочки — доверенные прокси: берётся самый левый доверенный хоп.
    assert http_security.resolve_client_ip(
        "127.0.0.1", ["10.0.0.3, 10.0.0.4"], TRUSTED
    ) == "10.0.0.3"
    # Несколько строк заголовка объединяются как цепочка.
    assert http_security.resolve_client_ip(
        "127.0.0.1", ["6.6.6.6", "198.51.100.7"], TRUSTED
    ) == "198.51.100.7"
    # IPv4-mapped IPv6 от доверенного peer.
    assert http_security.resolve_client_ip(
        "::ffff:127.0.0.1", ["198.51.100.7"], TRUSTED
    ) == "198.51.100.7"


def test_client_ip_stops_at_invalid_chain_entry():
    assert http_security.resolve_client_ip(
        "10.0.0.5", ["198.51.100.7, garbage"], TRUSTED
    ) == "10.0.0.5"
    assert http_security.resolve_client_ip(
        "10.0.0.5", ["not-an-ip"], TRUSTED
    ) == "10.0.0.5"
    assert http_security.resolve_client_ip("10.0.0.5", [], TRUSTED) == "10.0.0.5"
    assert http_security.resolve_client_ip(
        "10.0.0.5", ["10.0.0.9, 198.51.100.7, garbage"], TRUSTED
    ) == "10.0.0.5"


@pytest.mark.parametrize(
    "value",
    [
        "*", "localhost", "not-an-ip", "10.0.0.1/999", "10.0.0.1, bad",
        "https://10.0.0.1",
    ],
)
def test_invalid_trusted_proxies_config_fails_fast(tmp_path, monkeypatch, value):
    monkeypatch.setenv("DOCUMENT_MANAGER_TRUSTED_PROXIES", value)
    with pytest.raises(http_security.SecurityConfigError):
        create_app(tmp_path / "bad_proxy.db")


@pytest.mark.parametrize(
    "value",
    [
        "docs.example.ru", "https://docs.example.ru/app",
        "https://docs.example.ru?x=1", "https://docs.example.ru#top",
        "ftp://docs.example.ru", "https://user:pass@docs.example.ru",
        "https://docs.example.ru:99999", "null",
        "https://docs.example.ru, https://other.example",
    ],
)
def test_invalid_public_origin_config_fails_fast(tmp_path, monkeypatch, value):
    monkeypatch.setenv("DOCUMENT_MANAGER_PUBLIC_ORIGIN", value)
    with pytest.raises(http_security.SecurityConfigError):
        create_app(tmp_path / "bad_origin.db")


def test_public_origin_falls_back_to_render_external_url(monkeypatch):
    monkeypatch.setenv("RENDER_EXTERNAL_URL", "https://documentmanager-demo.onrender.com")
    assert http_security.load_public_origin() == (
        "https", "documentmanager-demo.onrender.com", 443,
    )
    # Явная настройка важнее платформенной переменной Render.
    monkeypatch.setenv("DOCUMENT_MANAGER_PUBLIC_ORIGIN", "https://docs.example.ru")
    assert http_security.load_public_origin() == ("https", "docs.example.ru", 443)


def test_invalid_render_external_url_fails_fast(monkeypatch):
    monkeypatch.setenv("RENDER_EXTERNAL_URL", "not a url")
    with pytest.raises(http_security.SecurityConfigError) as excinfo:
        http_security.load_public_origin()
    assert "RENDER_EXTERNAL_URL" in str(excinfo.value)


def test_parse_origin_normalizes_default_ports_and_case():
    assert http_security.parse_origin("HTTPS://Docs.Example.RU") == (
        "https", "docs.example.ru", 443,
    )
    assert http_security.parse_origin("https://docs.example.ru:443/") == (
        "https", "docs.example.ru", 443,
    )
    assert http_security.parse_origin("http://127.0.0.1:8000") == (
        "http", "127.0.0.1", 8000,
    )
    assert http_security.parse_origin("http://[::1]:8000") == (
        "http", "::1", 8000,
    )


def test_loopback_forwarded_headers_are_untrusted_by_default(tmp_path):
    app, _, _ = make_app(tmp_path, "default_no_proxy.db")
    assert app.state.trusted_proxies == ()
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        for index in range(5):
            response = client.post(
                "/api/v1/auth/login",
                json={"username": "admin", "password": "wrong"},
                headers={"X-Forwarded-For": f"198.51.100.{index + 1}"},
            )
            assert response.status_code == 401
        # Без явного DOCUMENT_MANAGER_TRUSTED_PROXIES адрес 127.0.0.1 не
        # считается прокси: X-Forwarded-For не создаёт новый ключ limiter.
        assert client.post(
            "/api/v1/auth/login",
            json={"username": "admin", "password": ADMIN_PASSWORD},
            headers={"X-Forwarded-For": "198.51.100.99"},
        ).status_code == 429


def test_untrusted_peer_cannot_spoof_login_ip_with_forwarded_for(tmp_path):
    app, _, _ = make_app(tmp_path, "untrusted_xff.db")
    with TestClient(app, client=("203.0.113.9", 50000)) as client:
        for index in range(5):
            response = client.post(
                "/api/v1/auth/login",
                json={"username": "admin", "password": "wrong"},
                headers={"X-Forwarded-For": f"198.51.100.{index + 1}"},
            )
            assert response.status_code == 401
        blocked = client.post(
            "/api/v1/auth/login",
            json={"username": "admin", "password": ADMIN_PASSWORD},
            headers={"X-Forwarded-For": "198.51.100.99"},
        )
        assert blocked.status_code == 429


def test_trusted_proxy_resolves_real_client_and_ignores_spoofed_prefix(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("DOCUMENT_MANAGER_TRUSTED_PROXIES", "127.0.0.1")
    app, _, _ = make_app(tmp_path, "trusted_xff.db")
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        for _ in range(5):
            response = client.post(
                "/api/v1/auth/login",
                json={"username": "admin", "password": "wrong"},
                headers={"X-Forwarded-For": "198.51.100.7"},
            )
            assert response.status_code == 401
        # Другой реальный клиент за тем же прокси не заблокирован.
        other = client.post(
            "/api/v1/auth/login",
            json={"username": "admin", "password": "wrong"},
            headers={"X-Forwarded-For": "198.51.100.8"},
        )
        assert other.status_code == 401
        # Подделанный левый адрес не обходит блокировку 198.51.100.7.
        spoofed = client.post(
            "/api/v1/auth/login",
            json={"username": "admin", "password": ADMIN_PASSWORD},
            headers={"X-Forwarded-For": "6.6.6.6, 198.51.100.7"},
        )
        assert spoofed.status_code == 429
        # Адрес самого прокси не становится ключом вместо клиента.
        proxy_key_blocked = client.post(
            "/api/v1/auth/login",
            json={"username": "admin", "password": "wrong"},
            headers={"X-Forwarded-For": "198.51.100.9"},
        )
        assert proxy_key_blocked.status_code == 401


# ---------------------------------------------------------------------------
# 3. CSRF: Origin/Referer, PUBLIC_ORIGIN, reverse proxy
# ---------------------------------------------------------------------------


@contextmanager
def _cookie_client(app, base_url="http://testserver", client=("testclient", 50000)):
    with TestClient(app, base_url=base_url, client=client) as test_client:
        assert login(test_client, "admin", ADMIN_PASSWORD).status_code == 200
        yield test_client


def test_csrf_http_https_ports_and_default_port_normalization(tmp_path):
    # Нестандартный HTTP-порт.
    app, _, _ = make_app(tmp_path, "csrf_port.db")
    with _cookie_client(app, "http://127.0.0.1:8000") as client:
        payload = sample_document(title="Порт")
        assert client.post(
            "/api/v1/documents", json=payload,
            headers={"Origin": "http://127.0.0.1:8000"},
        ).status_code == 201
        for bad in (
            "http://127.0.0.1:8001", "http://127.0.0.1", "https://127.0.0.1:8000",
            "http://localhost:8000", "http://127.0.0.1:8000.evil.example",
        ):
            assert client.post(
                "/api/v1/documents", json=payload, headers={"Origin": bad}
            ).status_code == 403, bad
        assert client.post(
            "/api/v1/documents", json=payload,
            headers={"Referer": "http://127.0.0.1:8000/app?x=1#frag"},
        ).status_code == 201
        assert client.post(
            "/api/v1/documents", json=payload,
            headers={"Referer": "http://127.0.0.1:8001/app"},
        ).status_code == 403
        # Отсутствие и Origin, и Referer — отказ.
        assert client.post(
            "/api/v1/documents", json=payload
        ).status_code == 403

    # HTTP с портом по умолчанию (80): явный :80 эквивалентен отсутствию порта.
    app2, _, _ = make_app(tmp_path, "csrf_default_http.db")
    with _cookie_client(app2, "http://127.0.0.1") as client:
        payload = sample_document()
        assert client.post(
            "/api/v1/documents", json=payload,
            headers={"Origin": "http://127.0.0.1"},
        ).status_code == 201
        assert client.post(
            "/api/v1/documents", json=payload,
            headers={"Origin": "http://127.0.0.1:80"},
        ).status_code == 201
        assert client.post(
            "/api/v1/documents", json=payload,
            headers={"Origin": "https://127.0.0.1"},
        ).status_code == 403
        assert client.post(
            "/api/v1/documents", json=payload,
            headers={"Origin": "http://127.0.0.1:443"},
        ).status_code == 403

    # HTTPS (443) и другой HTTPS-порт.
    app3, _, _ = make_app(tmp_path, "csrf_https.db")
    with _cookie_client(app3, "https://docs.local") as client:
        payload = sample_document()
        assert client.post(
            "/api/v1/documents", json=payload,
            headers={"Origin": "https://docs.local:443"},
        ).status_code == 201
        assert client.post(
            "/api/v1/documents", json=payload,
            headers={"Origin": "http://docs.local"},
        ).status_code == 403
        assert client.post(
            "/api/v1/documents", json=payload,
            headers={"Origin": "https://docs.local:444"},
        ).status_code == 403
        assert client.post(
            "/api/v1/documents", json=payload,
            headers={"Referer": "https://docs.local/app"},
        ).status_code == 201
        assert client.post(
            "/api/v1/documents", json=payload,
            headers={"Referer": "https://docs.local:8443/app"},
        ).status_code == 403


def test_public_origin_takes_priority_over_request_headers(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("DOCUMENT_MANAGER_PUBLIC_ORIGIN", "https://docs.example.ru")
    app, _, _ = make_app(tmp_path, "csrf_public.db")
    with _cookie_client(app, "http://127.0.0.1:8000") as client:
        payload = sample_document(title="Публичный")
        # Origin публичный (в т.ч. с явным портом по умолчанию) — разрешён,
        # даже если сам запрос пришёл на внутренний HTTP-адрес.
        assert client.post(
            "/api/v1/documents", json=payload,
            headers={"Origin": "https://docs.example.ru"},
        ).status_code == 201
        assert client.post(
            "/api/v1/documents", json=payload,
            headers={"Origin": "https://docs.example.ru:443"},
        ).status_code == 201
        assert client.post(
            "/api/v1/documents", json=payload,
            headers={"Referer": "https://docs.example.ru/app/docs"},
        ).status_code == 201
        # Origin запроса/подделанный forwarded при наличии PUBLIC_ORIGIN не помогают.
        for headers in (
            {"Origin": "http://127.0.0.1:8000"},
            {"Origin": "http://docs.example.ru"},
            {"Origin": "https://docs.example.ru:8443"},
            {"Origin": "https://docs.example.ru.evil.example"},
            {"Origin": "null"},
            {"Origin": "https://user@docs.example.ru"},
            {"Referer": "http://docs.example.ru/app"},
            {"Referer": "null"},
            {"Referer": "not-a-url"},
            {
                "Origin": "https://docs.example.ru",
                "Referer": "http://evil.example/app",
                # Origin имеет приоритет, поэтому этот запрос разрешён.
            },
        ):
            response = client.post(
                "/api/v1/documents", json=payload, headers=headers
            )
            expected = 201 if headers.get("Origin") == "https://docs.example.ru" else 403
            assert response.status_code == expected, headers
        missing = client.post("/api/v1/documents", json=payload)
        assert missing.status_code == 403
        assert "подтвердить источник" in missing.json()["detail"]

    # PUBLIC_ORIGIN с нестандартным портом: порт входит в ожидаемый origin.
    monkeypatch.setenv(
        "DOCUMENT_MANAGER_PUBLIC_ORIGIN", "https://docs.example.ru:8443"
    )
    app2, _, _ = make_app(tmp_path, "csrf_public_port.db")
    with _cookie_client(app2, "http://127.0.0.1:8000") as client:
        payload = sample_document()
        assert client.post(
            "/api/v1/documents", json=payload,
            headers={"Origin": "https://docs.example.ru:8443"},
        ).status_code == 201
        for bad in (
            "https://docs.example.ru", "http://docs.example.ru:8443",
            "https://docs.example.ru:443",
        ):
            assert client.post(
                "/api/v1/documents", json=payload, headers={"Origin": bad}
            ).status_code == 403, bad


def test_public_origin_takes_priority_even_behind_trusted_proxy(
    tmp_path, monkeypatch
):
    # Даже доверенный прокси не может подменить публичный origin: при
    # заданном PUBLIC_ORIGIN forwarded-заголовки не участвуют в проверке.
    monkeypatch.setenv("DOCUMENT_MANAGER_PUBLIC_ORIGIN", "https://docs.example.ru")
    monkeypatch.setenv("DOCUMENT_MANAGER_TRUSTED_PROXIES", "127.0.0.1")
    app, _, _ = make_app(tmp_path, "csrf_public_behind_proxy.db")
    with _cookie_client(
        app, "http://internal:8000", client=("127.0.0.1", 50000)
    ) as client:
        payload = sample_document()
        spoofed = {
            "X-Forwarded-Proto": "https",
            "X-Forwarded-Host": "evil.example",
            "X-Forwarded-Port": "443",
        }
        assert client.post(
            "/api/v1/documents", json=payload,
            headers={**spoofed, "Origin": "https://evil.example"},
        ).status_code == 403
        assert client.post(
            "/api/v1/documents", json=payload,
            headers={**spoofed, "Origin": "http://internal:8000"},
        ).status_code == 403
        assert client.post(
            "/api/v1/documents", json=payload,
            headers={
                **spoofed,
                "Origin": "https://docs.example.ru",
            },
        ).status_code == 201
        # При PUBLIC_ORIGIN forwarded-заголовки (даже конфликтующие с
        # дописанными прокси) вообще не участвуют в проверке источника.
        assert client.post(
            "/api/v1/documents", json=payload,
            headers={
                "X-Forwarded-Host": "evil.example, docs.example.ru",
                "Origin": "https://docs.example.ru",
            },
        ).status_code == 201


def test_csrf_behind_trusted_reverse_proxy(tmp_path, monkeypatch):
    monkeypatch.setenv("DOCUMENT_MANAGER_TRUSTED_PROXIES", "127.0.0.1")
    app, _, _ = make_app(tmp_path, "csrf_trusted_proxy.db")
    proxy_client = ("127.0.0.1", 50000)
    with _cookie_client(
        app, "http://internal:8000", client=proxy_client
    ) as client:
        payload = sample_document(title="За прокси")
        proxy_headers = {
            "X-Forwarded-Proto": "https",
            "X-Forwarded-Host": "docs.example.ru",
        }
        # Браузер видит https://docs.example.ru, приложение — внутренний HTTP.
        assert client.post(
            "/api/v1/documents", json=payload,
            headers={**proxy_headers, "Origin": "https://docs.example.ru"},
        ).status_code == 201
        assert client.post(
            "/api/v1/documents", json=payload,
            headers={**proxy_headers, "Origin": "https://docs.example.ru:443"},
        ).status_code == 201
        # Внутренний и неверный схемы/порты отклоняются.
        for bad in (
            "http://internal:8000", "https://internal:8000",
            "http://docs.example.ru", "https://docs.example.ru:8443",
            "https://docs.example.ru.evil.example",
        ):
            assert client.post(
                "/api/v1/documents", json=payload,
                headers={**proxy_headers, "Origin": bad},
            ).status_code == 403, bad
        # Без forwarded-заголовков доверенный прокси даёт внутренний origin:
        # публичный Origin не совпадает (нужен PUBLIC_ORIGIN или заголовки).
        assert client.post(
            "/api/v1/documents", json=payload,
            headers={"Origin": "https://docs.example.ru"},
        ).status_code == 403
        assert client.post(
            "/api/v1/documents", json=payload,
            headers={"Origin": "http://internal:8000"},
        ).status_code == 201
        # Referer за прокси.
        assert client.post(
            "/api/v1/documents", json=payload,
            headers={**proxy_headers, "Referer": "https://docs.example.ru/app"},
        ).status_code == 201

    # Прокси с нестандартным публичным портом.
    with _cookie_client(
        app, "http://internal:8000", client=proxy_client
    ) as client:
        payload = sample_document()
        headers = {
            "X-Forwarded-Proto": "https",
            "X-Forwarded-Host": "docs.example.ru:8443",
        }
        assert client.post(
            "/api/v1/documents", json=payload,
            headers={**headers, "Origin": "https://docs.example.ru:8443"},
        ).status_code == 201
        assert client.post(
            "/api/v1/documents", json=payload,
            headers={**headers, "Origin": "https://docs.example.ru"},
        ).status_code == 403

    # Порт из X-Forwarded-Port (только от доверенного прокси).
    with _cookie_client(
        app, "http://internal:8000", client=proxy_client
    ) as client:
        payload = sample_document()
        headers = {
            "X-Forwarded-Proto": "https",
            "X-Forwarded-Host": "docs.example.ru",
            "X-Forwarded-Port": "9443",
        }
        assert client.post(
            "/api/v1/documents", json=payload,
            headers={**headers, "Origin": "https://docs.example.ru:9443"},
        ).status_code == 201
        assert client.post(
            "/api/v1/documents", json=payload,
            headers={**headers, "Origin": "https://docs.example.ru"},
        ).status_code == 403


def test_csrf_ignores_forwarded_headers_from_untrusted_peer(tmp_path, monkeypatch):
    # Доверенный диапазон задан, но peer 203.0.113.9 в него не входит.
    monkeypatch.setenv("DOCUMENT_MANAGER_TRUSTED_PROXIES", "10.0.0.0/8")
    app, _, _ = make_app(tmp_path, "csrf_untrusted_proxy.db")
    with _cookie_client(
        app, "http://internal:8000", client=("203.0.113.9", 50000)
    ) as client:
        payload = sample_document()
        spoofed_headers = {
            "X-Forwarded-Proto": "https",
            "X-Forwarded-Host": "docs.example.ru",
            "X-Forwarded-Port": "443",
            "Origin": "https://docs.example.ru",
        }
        assert client.post(
            "/api/v1/documents", json=payload, headers=spoofed_headers
        ).status_code == 403
        assert client.post(
            "/api/v1/documents", json=payload,
            headers={**spoofed_headers, "Origin": "http://internal:8000"},
        ).status_code == 201


def test_csrf_conflicting_or_malformed_forwarded_headers_fail_closed(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("DOCUMENT_MANAGER_TRUSTED_PROXIES", "127.0.0.1")
    app, _, _ = make_app(tmp_path, "csrf_proxy_conflict.db")
    proxy_client = ("127.0.0.1", 50000)
    with _cookie_client(
        app, "http://internal:8000", client=proxy_client
    ) as client:
        payload = sample_document()
        cases = [
            {"X-Forwarded-Proto": "http, https",
             "X-Forwarded-Host": "docs.example.ru"},
            {"X-Forwarded-Proto": "ftp",
             "X-Forwarded-Host": "docs.example.ru"},
            {"X-Forwarded-Proto": "https",
             "X-Forwarded-Host": "evil.example, docs.example.ru"},
            {"X-Forwarded-Proto": "https",
             "X-Forwarded-Host": "docs.example.ru/path"},
            {"X-Forwarded-Proto": "https",
             "X-Forwarded-Host": "user@docs.example.ru"},
            {"X-Forwarded-Proto": "https",
             "X-Forwarded-Host": "docs.example.ru",
             "X-Forwarded-Port": "abc"},
            {"X-Forwarded-Proto": "https",
             "X-Forwarded-Host": "docs.example.ru",
             "X-Forwarded-Port": "70000"},
            {"X-Forwarded-Proto": "https",
             "X-Forwarded-Host": "docs.example.ru",
             "X-Forwarded-Port": "443, 8443"},
        ]
        for headers in cases:
            for origin in (
                "https://docs.example.ru", "https://evil.example",
                "http://internal:8000",
            ):
                response = client.post(
                    "/api/v1/documents", json=payload,
                    headers={**headers, "Origin": origin},
                )
                assert response.status_code == 403, (headers, origin)
        # Одинаковые повторные значения (прокси добавил ещё одну строку)
        # нормализуются и принимаются.
        assert client.post(
            "/api/v1/documents", json=payload,
            headers={
                "X-Forwarded-Proto": "https, https",
                "X-Forwarded-Host": "docs.example.ru, docs.example.ru",
                "Origin": "https://docs.example.ru",
            },
        ).status_code == 201
        # Несколько строк заголовка с конфликтом тоже отклоняются.
        assert client.post(
            "/api/v1/documents", json=payload,
            headers=[
                ("X-Forwarded-Proto", "https"),
                ("X-Forwarded-Host", "evil.example"),
                ("X-Forwarded-Host", "docs.example.ru"),
                ("Origin", "https://docs.example.ru"),
            ],
        ).status_code == 403


def test_bearer_requests_without_origin_or_referer_are_not_blocked(tmp_path):
    app, _, _ = make_app(tmp_path, "csrf_bearer.db")
    with TestClient(app) as client:
        headers = bearer(token_for(client))
        # Чистим cookie, чтобы запрос был именно Bearer (Desktop).
        client.cookies.clear()
        created = client.post(
            "/api/v1/documents", json=sample_document(), headers=headers
        )
        assert created.status_code == 201
        document_id = created.json()["id"]
        assert client.put(
            f"/api/v1/documents/{document_id}",
            json=sample_document(title="Обновлён"), headers=headers,
        ).status_code == 200
        assert client.delete(
            f"/api/v1/documents/{document_id}", headers=headers
        ).status_code == 204
        # Даже «чужой» Origin не мешает Bearer-запросу.
        assert client.post(
            "/api/v1/documents", json=sample_document(),
            headers={**headers, "Origin": "http://evil.example"},
        ).status_code == 201
        # Выход по Bearer тоже без Origin/Referer.
        assert client.post("/api/v1/auth/logout", headers=headers).status_code == 200


def test_stale_cookie_does_not_block_login_but_cookie_logout_needs_origin(tmp_path):
    app, _, _ = make_app(tmp_path, "csrf_login_exempt.db")
    with TestClient(app, base_url="http://testserver") as client:
        assert login(client, "admin", ADMIN_PASSWORD).status_code == 200
        # Повторный вход с уже установленной cookie без Origin/Referer не
        # блокируется CSRF-проверкой (Desktop может нести старую cookie).
        assert login(client, "admin", ADMIN_PASSWORD).status_code == 200
        # Изменяющий запрос к документам с этой cookie без источника — 403.
        assert client.post(
            "/api/v1/documents", json=sample_document()
        ).status_code == 403
        # Выход без Origin/Referer отклоняется, сессия жива.
        assert client.post("/api/v1/auth/logout").status_code == 403
        assert client.get("/api/v1/auth/me").status_code == 200
        # С Referer того же origin выход проходит.
        assert client.post(
            "/api/v1/auth/logout", headers={"Referer": "http://testserver/app"}
        ).status_code == 200
        assert client.get("/api/v1/auth/me").status_code == 401


def test_trusted_proxy_without_forwarded_headers_keeps_local_http_working(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("DOCUMENT_MANAGER_TRUSTED_PROXIES", "127.0.0.1, ::1")
    app, _, _ = make_app(tmp_path, "csrf_local_trusted.db")
    with _cookie_client(
        app, "http://127.0.0.1:8000", client=("127.0.0.1", 50000)
    ) as client:
        assert client.post(
            "/api/v1/documents", json=sample_document(),
            headers={"Origin": "http://127.0.0.1:8000"},
        ).status_code == 201
        assert client.post(
            "/api/v1/documents", json=sample_document(),
            headers={"Origin": "http://127.0.0.1:8001"},
        ).status_code == 403


# ---------------------------------------------------------------------------
# 4. Ошибки SQLite при удалении вложений и документов
# ---------------------------------------------------------------------------


def _client_with_attachment(tmp_path, db_name):
    app, db_path, storage = make_app(tmp_path, db_name)
    client = TestClient(app)
    client.__enter__()
    headers = bearer(token_for(client))
    return client, db_path, storage, headers


def test_main_disables_uvicorn_proxy_headers(monkeypatch):
    """Uvicorn не должен сам доверять forwarded-заголовкам от 127.0.0.1."""
    from backend import main as backend_main

    captured = {}

    def fake_run(app, **kwargs):
        captured.update(kwargs)
        captured["app"] = app

    monkeypatch.setattr(backend_main.uvicorn, "run", fake_run)
    backend_main.main()
    assert captured["proxy_headers"] is False
    assert captured["host"] == "127.0.0.1"
    assert captured["app"] is backend_main.app


def _create_document(client, headers, title="Документ"):
    response = client.post(
        "/api/v1/documents", json=sample_document(title=title), headers=headers
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _upload(client, headers, document_id, filename, content):
    response = client.post(
        f"/api/v1/documents/{document_id}/attachments",
        params={"filename": filename},
        content=content,
        headers={**headers, "Content-Type": "application/octet-stream"},
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _attachment_ids(client, headers, document_id):
    response = client.get(
        f"/api/v1/documents/{document_id}/attachments", headers=headers
    )
    assert response.status_code == 200
    return [item["id"] for item in response.json()]


def test_attachment_delete_sqlite_error_after_file_removed_is_controlled(
    tmp_path, monkeypatch
):
    client, db_path, storage, headers = _client_with_attachment(
        tmp_path, "del_attachment_db_error.db"
    )
    try:
        doc_a = _create_document(client, headers, "A")
        doc_b = _create_document(client, headers, "B")
        att_a = _upload(client, headers, doc_a, "a.pdf", b"file-a")
        att_b = _upload(client, headers, doc_b, "b.pdf", b"file-b")
        assert len(stored_files(storage)) == 2

        def fail_db(*args, **kwargs):
            raise sqlite3.OperationalError("database is locked")

        with mock.patch.object(
            attachment_repository, "delete_attachment", side_effect=fail_db
        ):
            failed = client.delete(
                f"/api/v1/documents/{doc_a}/attachments/{att_a}",
                headers=headers,
            )
        assert failed.status_code == 500
        detail = failed.json()["detail"]
        assert "базы данных" in detail
        assert "повторите" in detail.lower()

        # Файл A уже удалён, запись A осталась (контролируемое частичное
        # состояние); файл и запись B не затронуты.
        assert _attachment_ids(client, headers, doc_a) == [att_a]
        assert _attachment_ids(client, headers, doc_b) == [att_b]
        remaining = stored_files(storage)
        assert len(remaining) == 1
        assert remaining[0].read_bytes() == b"file-b"
        assert attachments.find_orphan_files(db_path, storage) == []
        missing = attachments.find_missing_files(db_path, storage)
        assert [item["id"] for item in missing] == [att_a]
        # Скачивание записи без файла — 404, а не 500.
        assert client.get(
            f"/api/v1/documents/{doc_a}/attachments/{att_a}/download",
            headers=headers,
        ).status_code == 404
        # Документ A и его метаданные доступны.
        assert client.get(
            f"/api/v1/documents/{doc_a}", headers=headers
        ).status_code == 200
        assert client.get(
            f"/api/v1/documents/{doc_b}/attachments/{att_b}/download",
            headers=headers,
        ).content == b"file-b"

        # Повтор после устранения ошибки БД идемпотентно доводит удаление.
        retried = client.delete(
            f"/api/v1/documents/{doc_a}/attachments/{att_a}", headers=headers
        )
        assert retried.status_code == 204
        assert _attachment_ids(client, headers, doc_a) == []
        assert _attachment_ids(client, headers, doc_b) == [att_b]
        assert [path.read_bytes() for path in stored_files(storage)] == [b"file-b"]
        assert attachments.find_orphan_files(db_path, storage) == []
        assert attachments.find_missing_files(db_path, storage) == []
        # Повторное удаление уже удалённого вложения — 404, данные целы.
        assert client.delete(
            f"/api/v1/documents/{doc_a}/attachments/{att_a}", headers=headers
        ).status_code == 404
        assert client.delete(
            f"/api/v1/documents/{doc_b}", headers=headers
        ).status_code == 204
        assert stored_files(storage) == []
    finally:
        client.__exit__(None, None, None)


def test_attachment_delete_sqlite_error_before_file_removal_keeps_everything(
    tmp_path, monkeypatch
):
    client, db_path, storage, headers = _client_with_attachment(
        tmp_path, "del_attachment_read_error.db"
    )
    try:
        doc_id = _create_document(client, headers)
        att_id = _upload(client, headers, doc_id, "a.pdf", b"data")
        real_get = attachment_repository.get_attachment

        def fail_first_get(*args, **kwargs):
            if fail_first_get.fail:
                fail_first_get.fail = False
                raise sqlite3.OperationalError("database is locked")
            return real_get(*args, **kwargs)

        fail_first_get.fail = True
        with mock.patch.object(
            attachment_repository, "get_attachment", side_effect=fail_first_get
        ):
            failed = client.delete(
                f"/api/v1/documents/{doc_id}/attachments/{att_id}",
                headers=headers,
            )
        assert failed.status_code == 500
        assert "базы данных" in failed.json()["detail"]
        # Ни файл, ни запись не тронуты — повтор безопасен.
        assert _attachment_ids(client, headers, doc_id) == [att_id]
        assert len(stored_files(storage)) == 1
        assert attachments.find_missing_files(db_path, storage) == []
        retried = client.delete(
            f"/api/v1/documents/{doc_id}/attachments/{att_id}", headers=headers
        )
        assert retried.status_code == 204
        assert _attachment_ids(client, headers, doc_id) == []
        assert stored_files(storage) == []
    finally:
        client.__exit__(None, None, None)


def test_document_delete_sqlite_error_after_files_removed_is_controlled(
    tmp_path, monkeypatch
):
    client, db_path, storage, headers = _client_with_attachment(
        tmp_path, "del_document_db_error.db"
    )
    try:
        doc_a = _create_document(client, headers, "A")
        doc_b = _create_document(client, headers, "B")
        att_a1 = _upload(client, headers, doc_a, "a1.pdf", b"a1")
        att_a2 = _upload(client, headers, doc_a, "a2.txt", b"a2")
        att_b = _upload(client, headers, doc_b, "b.pdf", b"keep-b")
        assert len(stored_files(storage)) == 3

        def fail_db(*args, **kwargs):
            raise sqlite3.OperationalError("database is locked")

        with mock.patch.object(repository, "delete_document", side_effect=fail_db):
            failed = client.delete(
                f"/api/v1/documents/{doc_a}", headers=headers
            )
        assert failed.status_code == 500
        detail = failed.json()["detail"]
        assert "базы данных" in detail
        assert "повторите" in detail.lower()

        # Документ A и все его метаданные на месте, но его файлы уже удалены.
        assert client.get(
            f"/api/v1/documents/{doc_a}", headers=headers
        ).status_code == 200
        assert sorted(_attachment_ids(client, headers, doc_a)) == sorted(
            [att_a1, att_a2]
        )
        # Документ B и его файл/метаданные не затронуты.
        assert client.get(
            f"/api/v1/documents/{doc_b}", headers=headers
        ).status_code == 200
        assert _attachment_ids(client, headers, doc_b) == [att_b]
        remaining = stored_files(storage)
        assert [path.read_bytes() for path in remaining] == [b"keep-b"]
        assert attachments.find_orphan_files(db_path, storage) == []
        missing = attachments.find_missing_files(db_path, storage)
        assert sorted(item["id"] for item in missing) == sorted([att_a1, att_a2])
        assert client.get(
            f"/api/v1/documents/{doc_b}/attachments/{att_b}/download",
            headers=headers,
        ).content == b"keep-b"

        # Повтор пропускает уже отсутствующие файлы и удаляет документ A.
        retried = client.delete(f"/api/v1/documents/{doc_a}", headers=headers)
        assert retried.status_code == 204
        assert client.get(
            f"/api/v1/documents/{doc_a}", headers=headers
        ).status_code == 404
        with sqlite3.connect(db_path) as connection:
            assert connection.execute(
                "SELECT COUNT(*) FROM attachments WHERE document_id = ?", (doc_a,)
            ).fetchone()[0] == 0
        # B по-прежнему цел.
        assert [path.read_bytes() for path in stored_files(storage)] == [b"keep-b"]
        assert client.get(
            f"/api/v1/documents/{doc_b}/attachments/{att_b}/download",
            headers=headers,
        ).content == b"keep-b"
        # Повторное удаление уже удалённого документа — 404.
        assert client.delete(
            f"/api/v1/documents/{doc_a}", headers=headers
        ).status_code == 404
        assert attachments.find_orphan_files(db_path, storage) == []
        assert attachments.find_missing_files(db_path, storage) == []
        # Завершающая очистка B.
        assert client.delete(
            f"/api/v1/documents/{doc_b}", headers=headers
        ).status_code == 204
        assert stored_files(storage) == []
    finally:
        client.__exit__(None, None, None)


def test_reconcile_missing_files_is_targeted_and_never_deletes_files(tmp_path):
    app, db_path, storage = make_app(tmp_path, "reconcile.db")
    with TestClient(app) as client:
        headers = bearer(token_for(client))
        doc_a = _create_document(client, headers, "A")
        doc_b = _create_document(client, headers, "B")
        att_a1 = _upload(client, headers, doc_a, "a1.pdf", b"a1")
        att_a2 = _upload(client, headers, doc_a, "a2.pdf", b"a2")
        att_b = _upload(client, headers, doc_b, "b.pdf", b"b")

        by_id = {
            item["id"]: item["stored_name"]
            for item in attachment_repository.list_attachments(db_path, doc_a)
        }
        by_id.update({
            item["id"]: item["stored_name"]
            for item in attachment_repository.list_attachments(db_path, doc_b)
        })
        stored_a1 = attachments.resolve_stored_path(storage, by_id[att_a1])
        stored_b = attachments.resolve_stored_path(storage, by_id[att_b])
        # Имитируем частичное удаление: файлы a1 и b исчезли, записи остались.
        stored_a1.unlink()
        stored_b.unlink()
        # Посторонний файл-сирота не должен удаляться согласованием.
        stray = storage / "stray.pdf"
        stray.write_bytes(b"stray")
        # Внешний файл, на который указывает некорректный stored_name.
        outside = tmp_path / "outside.pdf"
        outside.write_bytes(b"outside")
        external_id = attachment_repository.create_attachment(
            db_path,
            document_id=doc_a,
            original_name="external.pdf",
            stored_name="../outside.pdf",
            content_type="application/pdf",
            size_bytes=7,
            sha256="0" * 64,
            uploaded_by="admin",
            uploaded_at="2026-01-15T10:00:00Z",
        )["id"]

        # Согласование только для конкретного вложения a1.
        assert attachments.reconcile_missing_files(
            db_path, storage, doc_a, att_a1
        ) == 1
        assert sorted(_attachment_ids(client, headers, doc_a)) == sorted(
            [att_a2, external_id]
        )
        assert _attachment_ids(client, headers, doc_b) == [att_b]
        # Существующий файл a2, метаданные b (с отсутствующим файлом),
        # сирота и внешний файл не тронуты.
        assert attachments.resolve_stored_path(storage, by_id[att_a2]).is_file()
        assert stray.is_file()
        assert outside.is_file()

        # Неверная пара document_id/attachment_id ничего не удаляет.
        assert attachments.reconcile_missing_files(
            db_path, storage, doc_b, att_a2
        ) == 0
        assert attachments.reconcile_missing_files(
            db_path, storage, doc_b, att_a1
        ) == 0
        assert _attachment_ids(client, headers, doc_b) == [att_b]

        # Для документа A: удаляется запись с отсутствующим/небезопасным
        # stored_name (external_id), но не существующий файл a2.
        assert attachments.reconcile_missing_files(
            db_path, storage, doc_a
        ) == 1
        assert _attachment_ids(client, headers, doc_a) == [att_a2]
        assert attachments.resolve_stored_path(storage, by_id[att_a2]).is_file()
        assert outside.is_file()  # путь вне storage никогда не трогается

        # Для документа B удаляется только его запись с отсутствующим файлом.
        assert attachments.reconcile_missing_files(
            db_path, storage, doc_b
        ) == 1
        assert _attachment_ids(client, headers, doc_b) == []
        assert stray.is_file()
        assert sorted(path.name for path in stored_files(storage)) == sorted(
            [stray.name, attachments.resolve_stored_path(
                storage, by_id[att_a2]
            ).name]
        )
        # Документы и оставшееся вложение A продолжают работать.
        assert client.get(
            f"/api/v1/documents/{doc_a}/attachments/{att_a2}/download",
            headers=headers,
        ).content == b"a2"
        # Повторное согласование идемпотентно.
        assert attachments.reconcile_missing_files(
            db_path, storage, doc_a
        ) == 0
        assert attachments.reconcile_missing_files(
            db_path, storage, doc_b
        ) == 0
