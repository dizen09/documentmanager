'use strict';

// Сценарий гонок Web-интерфейса. Запускается из tests/test_web_race.py
// через Node.js: app.js выполняется в минимальной заглушке DOM/fetch.

const assert = require('node:assert');
const path = require('node:path');

const appPath = process.argv[2];
if (!appPath) throw new Error('Не передан путь к app.js');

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
  addEventListener() {},
  dispatchEvent() {}
};
global.DocumentApi = global.window.DocumentApi = null;

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}

const queues = { list: [], stats: [], get: [], attachments: [], users: [] };
function enqueue(name, payload) {
  const item = deferred();
  queues[name].push({ def: item, payload });
  return item.promise;
}

window.DocumentApi = {
  health: () => Promise.resolve({ status: 'ok' }),
  me: () => Promise.resolve({ id: 1, username: 'admin', role: 'admin' }),
  login: () => Promise.resolve({ user: { id: 1, username: 'admin', role: 'admin' } }),
  logout: () => Promise.resolve({ status: 'ok' }),
  list: () => enqueue('list'),
  stats: () => enqueue('stats'),
  get: () => enqueue('get'),
  listAttachments: () => enqueue('attachments'),
  listUsers: () => enqueue('users'),
  create: () => Promise.resolve({}),
  update: () => Promise.resolve({}),
  remove: () => Promise.resolve(null),
  createUser: () => Promise.resolve({}),
  setUserRole: () => Promise.resolve({}),
  deleteUser: () => Promise.resolve(null),
  revokeSessions: () => Promise.resolve({ revoked: 0 }),
  uploadAttachment: () => Promise.resolve({}),
  deleteAttachment: () => Promise.resolve(null),
  attachmentDownloadUrl: (d, a) => `/download/${d}/${a}`
};
global.DocumentApi = window.DocumentApi;

const flush = () => new Promise(resolve => setImmediate(resolve));
const take = (name, index = 0) => {
  const entry = queues[name][index];
  assert.ok(entry, `нет ожидающего запроса ${name}[${index}]`);
  return entry;
};
const click = (selector) => {
  const el = element(selector);
  assert.ok(el.listeners.click && el.listeners.click.length, `нет click у ${selector}`);
  return el.listeners.click[0]({ preventDefault() {} });
};
const item = (id, title, extra = {}) => ({
  id,
  title,
  category: 'Договор',
  date: '2026-01-15',
  description: '',
  status: 'Новый',
  ...extra
});
const statsPayload = (total, statusCounts, category) => ({
  total,
  status_counts: statusCounts.map(([value, count]) => ({ value, count })),
  categories: [category],
  statuses: ['Новый']
});
const attachment = (id, documentId, filename) => ({
  id,
  document_id: documentId,
  filename,
  content_type: 'application/pdf',
  size_bytes: 10,
  sha256: 'a'.repeat(64),
  uploaded_by: 'admin',
  uploaded_at: '2026-01-15T10:00:00Z'
});

(async () => {
  require(path.resolve(appPath));
  await flush();

  // Начальная загрузка: список #1 и сводка #1.
  assert.strictEqual(queues.list.length, 1);
  assert.strictEqual(queues.stats.length, 1);

  // Пользователи #1, затем возврат к документам → список #2, сводка #2.
  click('#nav-users');
  await flush();
  assert.strictEqual(queues.users.length, 1);
  click('#nav-documents');
  await flush();
  assert.strictEqual(queues.list.length, 2);
  assert.strictEqual(queues.stats.length, 2);

  // Сводка: новый ответ приходит раньше старого, старый игнорируется.
  take('stats', 1).def.resolve(
    statsPayload(99, [['Новый', 2], ['Проверен', 3]], 'Договор')
  );
  take('stats', 0).def.resolve(statsPayload(1, [['Новый', 1]], 'STALE'));
  await flush();
  assert.strictEqual(String(element('#stat-total').textContent), '99');
  assert.strictEqual(String(element('#stat-new').textContent), '2');
  assert.strictEqual(String(element('#stat-done').textContent), '3');
  assert.ok(element('#category-options').innerHTML.includes('Договор'));
  assert.ok(!element('#category-options').innerHTML.includes('STALE'));

  // Список: применяется только последний запрос.
  take('list', 1).def.resolve({
    items: [item(2, 'NEW DOC')], total: 1, limit: 20, offset: 0
  });
  take('list', 0).def.resolve({
    items: [item(1, 'OLD DOC')], total: 1, limit: 20, offset: 0
  });
  await flush();
  assert.ok(element('#documents-body').innerHTML.includes('NEW DOC'));
  assert.ok(!element('#documents-body').innerHTML.includes('OLD DOC'));

  // Карточка документа: старый ответ не должен перезаписать новую.
  const clickRow = (action, id) => element('#documents-body').listeners.click[0]({
    target: { closest: () => ({ dataset: { action, id: String(id) } }) }
  });
  clickRow('view', 2);
  await flush();
  clickRow('view', 3);
  await flush();
  assert.strictEqual(queues.get.length, 2);
  take('get', 1).def.resolve(item(3, 'DETAIL NEW'));
  await flush();
  assert.ok(element('#details-content').innerHTML.includes('DETAIL NEW'));
  assert.strictEqual(queues.attachments.length, 1);
  take('get', 0).def.resolve(item(2, 'DETAIL OLD'));
  await flush();
  assert.ok(element('#details-content').innerHTML.includes('DETAIL NEW'));
  assert.ok(!element('#details-content').innerHTML.includes('DETAIL OLD'));
  assert.strictEqual(queues.attachments.length, 1);

  // Вложения: открытие другого документа и ответы в обратном порядке.
  clickRow('view', 4);
  await flush();
  take('get', 2).def.resolve(item(4, 'DETAIL 4'));
  await flush();
  assert.strictEqual(queues.attachments.length, 2);
  take('attachments', 1).def.resolve([attachment(20, 4, 'NEW.pdf')]);
  take('attachments', 0).def.resolve([attachment(10, 3, 'OLD.pdf')]);
  await flush();
  assert.ok(element('#attachments-list').innerHTML.includes('NEW.pdf'));
  assert.ok(!element('#attachments-list').innerHTML.includes('OLD.pdf'));

  // Готовим зависшие запросы перед выходом из системы.
  click('#nav-users');
  await flush();
  click('#nav-documents');
  await flush();
  clickRow('view', 5);
  await flush();

  const beforeLogout = {
    total: element('#stat-total').textContent,
    documents: element('#documents-body').innerHTML,
    details: element('#details-content').innerHTML
  };
  await click('#logout-button');
  await flush();

  // Ответы, пришедшие после выхода, не отрисовываются.
  take('list', 2).def.resolve({
    items: [item(9, 'STALE AFTER LOGOUT')], total: 1, limit: 20, offset: 0
  });
  take('stats', 2).def.resolve(statsPayload(777, [['Новый', 777]], 'STALE'));
  take('users', 1).def.resolve([{ id: 1, username: 'STALEUSER', role: 'admin' }]);
  take('get', 3).def.resolve(item(5, 'STALE DETAIL'));
  await flush();

  assert.strictEqual(element('#stat-total').textContent, beforeLogout.total);
  assert.notStrictEqual(String(element('#stat-total').textContent), '777');
  assert.strictEqual(element('#documents-body').innerHTML, beforeLogout.documents);
  assert.ok(!element('#documents-body').innerHTML.includes('STALE AFTER LOGOUT'));
  assert.strictEqual(element('#details-content').innerHTML, beforeLogout.details);
  assert.ok(!element('#users-body').innerHTML.includes('STALEUSER'));

  console.log('WEB_RACE_OK');
})().catch(error => {
  console.error(error);
  process.exit(1);
});
