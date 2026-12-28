'use strict';

// Stage 5.2: гонка Web-авторизации с реальными web/js/api.js и web/js/app.js.
// Сценарий: старый запрос → выход → повторный вход другим пользователем →
// запоздавшие ответы (включая 401) старой сессии не завершают новую сессию.
// Запускается из tests/test_web_race.py через Node.js.

const assert = require('node:assert');
const path = require('node:path');

const apiPath = process.argv[2];
const appPath = process.argv[3];
if (!apiPath || !appPath) {
  throw new Error('Не переданы пути к api.js и app.js');
}

function makeElement() {
  return {
    hidden: false,
    textContent: '',
    innerHTML: '',
    value: '',
    disabled: false,
    files: null,
    dataset: {},
    open: false,
    listeners: {},
    classList: { toggle() {}, add() {}, remove() {} },
    addEventListener(type, fn) {
      (this.listeners[type] ||= []).push(fn);
    },
    append() {},
    remove() {},
    focus() {},
    reset() {},
    showModal() { this.open = true; },
    close() { this.open = false; },
    querySelector() { return makeElement(); }
  };
}

const elements = new Map();
function element(selector) {
  if (!elements.has(selector)) elements.set(selector, makeElement());
  return elements.get(selector);
}

const windowListeners = {};
let unauthorizedEvents = 0;

const CustomEventImpl = typeof CustomEvent === 'function'
  ? CustomEvent
  : class CustomEvent {
    constructor(type, init = {}) {
      this.type = type;
      this.detail = init.detail;
    }
  };
global.CustomEvent = CustomEventImpl;

global.document = {
  querySelector: element,
  querySelectorAll: () => [],
  createElement: makeElement,
  addEventListener() {}
};
global.window = {
  setTimeout: () => 0,
  clearTimeout: () => {},
  confirm: () => true,
  addEventListener(type, fn) { (windowListeners[type] ||= []).push(fn); },
  dispatchEvent(event) {
    if (event.type === 'dm:unauthorized') unauthorizedEvents += 1;
    (windowListeners[event.type] || []).forEach(fn => fn(event));
    return true;
  }
};

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}

const pending = [];
function expect(method, matcher, label) {
  const entry = { method, matcher, label, def: deferred(), started: false };
  pending.push(entry);
  return entry;
}

function jsonResponse(status, payload) {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => payload
  };
}

global.fetch = (url, options = {}) => {
  const method = (options.method || 'GET').toUpperCase();
  const text = String(url);
  if (method === 'GET' && text === '/health') {
    return Promise.resolve(jsonResponse(200, { status: 'ok' }));
  }
  const index = pending.findIndex(entry => entry.method === method && entry.matcher(text));
  assert.ok(index >= 0, `неожиданный запрос ${method} ${text}`);
  const entry = pending.splice(index, 1)[0];
  entry.url = text;
  entry.started = true;
  return entry.def.promise;
};

const flush = () => new Promise(resolve => setImmediate(resolve));
async function until(predicate, message = 'условие не выполнено') {
  for (let i = 0; i < 100; i += 1) {
    if (predicate()) return;
    await flush();
  }
  throw new Error(`timeout: ${message}`);
}
const resolveEntry = (entry, status, payload) => {
  entry.def.resolve(jsonResponse(status, payload));
};

const doc = (id, title) => ({
  id, title, category: 'Договор', date: '2026-01-15',
  description: '', status: 'Новый'
});
const stats = (total, category) => ({
  total,
  status_counts: [{ value: 'Новый', count: total }],
  categories: [category],
  statuses: ['Новый']
});
const click = selector => {
  const el = element(selector);
  assert.ok(el.listeners.click && el.listeners.click.length, `нет click у ${selector}`);
  return el.listeners.click[0]({ preventDefault() {} });
};

(async () => {
  require(path.resolve(apiPath));
  assert.ok(global.window.DocumentApi, 'api.js должен установить window.DocumentApi');
  global.DocumentApi = global.window.DocumentApi;
  assert.strictEqual(typeof global.DocumentApi.authGeneration, 'function');

  // --- Начальная сессия (admin): health отвечает сразу, me — управляемый. ---
  const meInitial = expect('GET', u => u === '/api/v1/auth/me', 'me-initial');
  require(path.resolve(appPath));

  await until(() => meInitial.started, 'начальный /auth/me не отправлен');
  resolveEntry(meInitial, 200, { id: 1, username: 'admin', role: 'admin' });
  // Регистрируем ожидания до того, как enterApp успеет вызвать fetch.
  const oldList = expect('GET', u => u.startsWith('/api/v1/documents?'), 'old-list');
  const oldStats = expect('GET', u => u === '/api/v1/documents/stats', 'old-stats');
  await until(() => oldList.started && oldStats.started, 'запросы admin не отправлены');

  assert.strictEqual(element('#user-name').textContent, 'admin');
  assert.strictEqual(element('#login-screen').hidden, true);
  assert.strictEqual(element('#app-shell').hidden, false);
  const adminGeneration = DocumentApi.authGeneration();

  // Прямой запрос старой сессии (тоже поколение admin).
  const oldDirect = expect(
    'GET', u => u === '/api/v1/documents/1', 'old-direct'
  );
  const oldDirectPromise = DocumentApi.get(1).catch(error => error);
  await until(() => oldDirect.started, 'старый прямой запрос не отправлен');
  assert.strictEqual(DocumentApi.authGeneration(), adminGeneration);

  // --- Выход: поколение авторизации увеличивается сразу. ---
  const logoutEntry = expect(
    'POST', u => u.endsWith('/api/v1/auth/logout'), 'logout'
  );
  const logoutDone = click('#logout-button');
  await until(() => logoutEntry.started, 'logout не отправлен');
  resolveEntry(logoutEntry, 200, { status: 'ok' });
  await logoutDone;
  await until(
    () => element('#login-screen').hidden === false
      && element('#app-shell').hidden === true,
    'экран входа не показан после выхода'
  );
  const generationAfterLogout = DocumentApi.authGeneration();
  assert.ok(generationAfterLogout > adminGeneration);

  // --- Повторный вход другим пользователем (editor1). ---
  const loginEntry = expect(
    'POST', u => u.endsWith('/api/v1/auth/login'), 'login-editor'
  );
  element('#login-username').value = 'editor1';
  element('#login-password').value = 'editor-password';
  const loginDone = element('#login-form').listeners.submit[0]({
    preventDefault() {}
  });
  await until(() => loginEntry.started, 'login не отправлен');
  resolveEntry(loginEntry, 200, {
    token: 'editor-token',
    user: { id: 2, username: 'editor1', role: 'editor' }
  });
  const newList = expect('GET', u => u.startsWith('/api/v1/documents?'), 'new-list');
  const newStats = expect(
    'GET', u => u === '/api/v1/documents/stats', 'new-stats'
  );
  await loginDone;
  await until(() => newList.started && newStats.started, 'запросы editor не отправлены');

  assert.strictEqual(element('#user-name').textContent, 'editor1');
  assert.strictEqual(element('#login-screen').hidden, true);
  assert.strictEqual(element('#app-shell').hidden, false);
  assert.ok(DocumentApi.authGeneration() > generationAfterLogout);

  // Новая сессия получает свои данные.
  resolveEntry(newList, 200, {
    items: [doc(20, 'EDITOR DOC')], total: 1, limit: 20, offset: 0
  });
  resolveEntry(newStats, 200, stats(1, 'Редактор'));
  await flush();
  await flush();
  assert.ok(element('#documents-body').innerHTML.includes('EDITOR DOC'));
  assert.strictEqual(String(element('#stat-total').textContent), '1');

  // --- Запоздавшие ответы старой сессии (включая 401) ---
  resolveEntry(oldList, 401, { detail: 'Сессия истекла' });
  resolveEntry(oldStats, 200, stats(999, 'STALE ADMIN'));
  resolveEntry(oldDirect, 401, { detail: 'Сессия истекла' });
  const oldDirectResult = await oldDirectPromise;
  await flush();
  await flush();

  assert.ok(oldDirectResult instanceof Error);
  assert.strictEqual(oldDirectResult.status, 401);
  // Старые 401 не породили dm:unauthorized и не завершили новую сессию.
  assert.strictEqual(unauthorizedEvents, 0);
  assert.strictEqual(element('#login-screen').hidden, true);
  assert.strictEqual(element('#app-shell').hidden, false);
  assert.strictEqual(element('#user-name').textContent, 'editor1');
  assert.ok(element('#documents-body').innerHTML.includes('EDITOR DOC'));
  assert.ok(!element('#documents-body').innerHTML.includes('STALE'));
  assert.strictEqual(String(element('#stat-total').textContent), '1');

  // --- Актуальный 401 новой сессии по-прежнему завершает сессию. ---
  const currentDirect = expect(
    'GET', u => u === '/api/v1/documents/99', 'current-direct'
  );
  const currentPromise = DocumentApi.get(99).catch(error => error);
  await until(() => currentDirect.started, 'актуальный запрос не отправлен');
  const editorGeneration = DocumentApi.authGeneration();
  resolveEntry(currentDirect, 401, { detail: 'Сессия истекла' });
  const currentResult = await currentPromise;
  await flush();
  await flush();

  assert.ok(currentResult instanceof Error);
  assert.strictEqual(currentResult.status, 401);
  assert.strictEqual(unauthorizedEvents, 1);
  assert.strictEqual(element('#login-screen').hidden, false);
  assert.strictEqual(element('#app-shell').hidden, true);
  assert.ok(element('#login-error').textContent.includes('Сессия'));
  assert.strictEqual(DocumentApi.authGeneration(), editorGeneration);

  console.log('WEB_AUTH_GENERATION_OK');
})().catch(error => {
  console.error(error);
  process.exit(1);
});
