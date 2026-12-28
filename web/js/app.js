(() => {
  'use strict';

  const $ = selector => document.querySelector(selector);
  const qsa = (root, selector) => {
    if (!root || typeof root.querySelectorAll !== 'function') return [];
    return Array.from(root.querySelectorAll(selector));
  };
  const ROLE_LABELS = { admin: 'Администратор', editor: 'Редактор', viewer: 'Наблюдатель' };
  // Синхронизировано с backend/attachments.py и backend/config.py; сервер проверяет сам.
  const ATTACHMENT_MAX_BYTES = 10 * 1024 * 1024;
  const ALLOWED_ATTACHMENT_EXTENSIONS = ['.pdf', '.txt', '.csv', '.rtf', '.doc', '.docx', '.xls', '.xlsx', '.ppt', '.pptx', '.odt', '.ods', '.odp', '.png', '.jpg', '.jpeg', '.gif', '.webp'];
  const INCOMING_STATUSES = ['Зарегистрировано', 'На рассмотрении', 'На исполнении', 'Ответ отправлен', 'Исполнено', 'Просрочено'];
  const OUTGOING_STATUSES = ['Черновик', 'Отправлено', 'Доставлено', 'Исполнено'];

  const state = {
    page: 0, pageSize: 20, total: 0,
    search: '', category: '', status: '',
    filters: { author: '', editor: '', branch_id: '', department_id: '', document_type: '', date_from: '', date_to: '', updated_from: '', updated_to: '' },
    sortBy: 'id', sortDir: 'desc',
    currentDocument: null, currentAttachments: [], documents: [], currentApproval: null, currentHistory: [],
    user: null, view: 'dashboard',
    meta: { loaded: false, categories: [], statuses: [], types: [], authors: [], editors: [], branches: [], departments: [], employees: [] },
    org: null,
    users: [],
    corr: { kind: 'incoming', page: 0, pageSize: 20, total: 0, search: '', status: '', assignee: '', date_from: '', date_to: '', sortBy: 'created_at', sortDir: 'desc', items: [], current: null, attachments: [] },
    contracts: { page: 0, pageSize: 20, total: 0, search: '', status: '', counterparty: '', responsible: '', expiring: '', overdueOnly: false, sortBy: 'created_at', sortDir: 'desc', items: [], current: null, attachments: [] },
    approvals: { page: 0, pageSize: 20, total: 0, view: 'all', status: '', items: [] },
    archive: { page: 0, pageSize: 20, total: 0, search: '', items: [] },
    analytics: { params: { date_from: '', date_to: '', branch_id: '', department_id: '' } },
    notifications: []
  };

  const canWrite = () => ['admin', 'editor'].includes(state.user?.role);
  const isAdmin = () => state.user?.role === 'admin';
  const roleLabel = role => `${ROLE_LABELS[role] || role} (${role})`;
  const initials = value => String(value || '?').trim().slice(0, 2).toLocaleUpperCase('ru') || '?';
  const escapeHtml = value => String(value ?? '').replace(/[&<>"']/g, char => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[char]);
  const defer = fn => {
    try { window.setTimeout(() => { try { fn(); } catch (_) { /* фоновая загрузка */ } }, 0); } catch (_) { /* нет таймера */ }
  };
  const hasApi = name => typeof DocumentApi !== 'undefined' && DocumentApi && typeof DocumentApi[name] === 'function';

  const statusClass = value => {
    const normalized = String(value || '').toLocaleLowerCase('ru');
    if (/(отклон|просроч|расторг|ошибк|просрочен)/.test(normalized)) return 'status-danger';
    if (/(на согласовании|на доработке|в работе|на исполнении|на рассмотрении|приостанов)/.test(normalized)) return 'status-progress';
    if (/(нов|зарегистр|черновик)/.test(normalized)) return 'status-new';
    if (/(провер|утвержд|заверш|готов|исполн|согласован|подписан|доставлен|отправлен)/.test(normalized)) return 'status-done';
    return 'status-other';
  };
  const statusPill = value => `<span class="status-pill ${statusClass(value)}">${escapeHtml(value || '—')}</span>`;

  // Защита от гонок: ответ применяется только если он от последнего запроса
  // своего вида в рамках текущей сессии.
  let sessionGeneration = 0;
  const requestVersions = {
    documents: 0, summary: 0, details: 0, attachments: 0, users: 0,
    dashboard: 0, filters: 0, correspondence: 0, corrDetails: 0, corrAttachments: 0,
    contracts: 0, contractDetails: 0, contractAttachments: 0,
    approvals: 0, approvalDetails: 0, archive: 0, org: 0, analytics: 0, notifications: 0
  };
  const beginRequest = name => {
    requestVersions[name] = (requestVersions[name] || 0) + 1;
    return { name, version: requestVersions[name], session: sessionGeneration };
  };
  const isCurrentRequest = ticket => (
    ticket.session === sessionGeneration
    && ticket.version === requestVersions[ticket.name]
  );

  const formatDate = value => {
    if (!value) return '—';
    const parts = String(value).slice(0, 10).split('-');
    return parts.length === 3 ? `${parts[2]}.${parts[1]}.${parts[0]}` : String(value);
  };
  const formatDateTime = value => {
    if (!value) return '—';
    const moment = new Date(value);
    if (Number.isNaN(moment.getTime())) return String(value);
    return moment.toLocaleString('ru-RU', { day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit' });
  };
  const formatFileSize = bytes => {
    const size = Number(bytes) || 0;
    if (size >= 1024 * 1024) return `${(size / (1024 * 1024)).toFixed(2).replace('.', ',')} МБ`;
    if (size >= 1024) return `${(size / 1024).toFixed(1).replace('.', ',')} КБ`;
    return `${size} Б`;
  };
  const formatAmount = (value, currency) => {
    if (value === null || value === undefined || value === '') return '—';
    const number = Number(value);
    if (Number.isNaN(number)) return '—';
    return `${number.toLocaleString('ru-RU', { maximumFractionDigits: 2 })} ${currency || ''}`.trim();
  };
  const todayIso = () => {
    const today = new Date();
    return `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, '0')}-${String(today.getDate()).padStart(2, '0')}`;
  };
  const plural = (number, one, few, many) => {
    const n = Math.abs(number) % 100;
    const last = n % 10;
    if (n > 10 && n < 20) return many;
    if (last > 1 && last < 5) return few;
    if (last === 1) return one;
    return many;
  };
  const showToast = (message, isError = false) => {
    const toast = document.createElement('div');
    toast.className = `toast${isError ? ' error' : ''}`;
    toast.textContent = message;
    $('#toast-region').append(toast);
    window.setTimeout(() => toast.remove(), 3600);
  };
  const setConnection = (online, label) => {
    const indicator = $('#connection-indicator');
    indicator.classList.toggle('offline', !online);
    indicator.innerHTML = `<i></i> ${online ? 'Сервер подключён' : escapeHtml(label || 'Нет соединения')}`;
  };
  const DIALOG_IDS = ['document-dialog', 'details-dialog', 'user-dialog', 'user-edit-dialog', 'correspondence-dialog', 'correspondence-details-dialog', 'contract-dialog', 'contract-details-dialog', 'approval-dialog', 'approval-details-dialog', 'branch-dialog', 'department-dialog', 'assignment-dialog'];
  const closeDialogs = () => {
    DIALOG_IDS.forEach(id => {
      const dialog = $(`#${id}`);
      if (dialog && dialog.open) dialog.close();
    });
  };
  const fillSelect = (selector, options, placeholder) => {
    const element = $(selector);
    if (!element) return;
    const current = element.value;
    const normalized = options.map(option => (typeof option === 'string' ? { value: option, label: option } : option));
    element.innerHTML = (placeholder !== undefined && placeholder !== null ? `<option value="">${escapeHtml(placeholder)}</option>` : '')
      + normalized.map(option => `<option value="${escapeHtml(option.value)}">${escapeHtml(option.label)}</option>`).join('');
    if (current !== undefined && current !== null && current !== '' && normalized.some(option => String(option.value) === String(current))) {
      element.value = current;
    } else if (placeholder !== undefined && placeholder !== null) {
      element.value = current || '';
    }
  };
  const fillOptions = (selector, values) => {
    $(selector).innerHTML = [...values].sort((a, b) => a.localeCompare(b, 'ru')).map(value => `<option value="${escapeHtml(value)}"></option>`).join('');
  };
  const closeOpenMenus = () => {
    qsa(document, '.menu').forEach(menu => { menu.hidden = true; });
    const panel = $('#notifications-panel');
    if (panel) panel.hidden = true;
  };

  // ------------------------------------------------------------------
  // Авторизация и навигация
  // ------------------------------------------------------------------

  function showLogin(message = '') {
    sessionGeneration += 1;
    closeDialogs();
    state.user = null;
    state.currentDocument = null;
    state.currentAttachments = [];
    state.currentApproval = null;
    state.documents = [];
    state.total = 0;
    state.page = 0;
    state.search = state.category = state.status = '';
    state.filters = { author: '', editor: '', branch_id: '', department_id: '', document_type: '', date_from: '', date_to: '', updated_from: '', updated_to: '' };
    if ($('#search-input')) $('#search-input').value = '';
    if ($('#category-filter')) $('#category-filter').value = '';
    if ($('#status-filter')) $('#status-filter').value = '';
    $('#app-shell').hidden = true;
    $('#login-screen').hidden = false;
    $('#login-form').reset();
    const error = $('#login-error');
    error.textContent = message;
    error.hidden = !message;
    const submit = $('#login-submit');
    submit.disabled = false;
    submit.textContent = 'Войти';
    $('#login-username').focus();
  }

  const VIEW_ELEMENTS = {
    dashboard: ['#dashboard-view'], documents: ['#documents-view'],
    incoming: ['#correspondence-view'], outgoing: ['#correspondence-view'],
    contracts: ['#contracts-view'], approvals: ['#approvals-view'],
    archive: ['#archive-view'], org: ['#org-view'], users: ['#users-view'],
    analytics: ['#analytics-view'], settings: ['#settings-view']
  };
  const VIEW_TITLES = {
    dashboard: 'Рабочее пространство', documents: 'Все документы',
    incoming: 'Входящая корреспонденция', outgoing: 'Исходящая корреспонденция',
    contracts: 'Договоры', approvals: 'Согласование', archive: 'Архив',
    org: 'Подразделения и филиалы', users: 'Пользователи',
    analytics: 'Отчётность и аналитика', settings: 'Настройки'
  };
  const ALL_VIEW_IDS = ['#dashboard-view', '#documents-view', '#correspondence-view', '#contracts-view', '#approvals-view', '#archive-view', '#org-view', '#users-view', '#analytics-view', '#settings-view'];

  function enterApp(user, profile) {
    // Новая сессия/пользователь: ответы запросов прошлой сессии устаревают.
    sessionGeneration += 1;
    state.user = profile ? { ...profile, ...user } : { ...user };
    $('#login-screen').hidden = true;
    $('#app-shell').hidden = false;
    $('#user-name').textContent = state.user.display_name || state.user.full_name || user.username;
    $('#user-role').textContent = roleLabel(user.role);
    $('#user-avatar').textContent = initials(user.username);
    $('#nav-users').hidden = !isAdmin();
    const writer = canWrite();
    $('#add-document').hidden = !writer;
    $('#dashboard-new-document').hidden = !writer;
    if ($('#add-correspondence')) $('#add-correspondence').hidden = !writer;
    if ($('#add-contract')) $('#add-contract').hidden = !writer;
    qsa(document, '[data-quick="new-incoming"], [data-quick="new-outgoing"], [data-quick="new-contract"]').forEach(btn => { btn.hidden = !writer; });
    if ($('#add-branch')) $('#add-branch').hidden = !isAdmin();
    if ($('#org-assign-user')) $('#org-assign-user').hidden = !isAdmin();
    $('#details-edit').hidden = !writer;
    if ($('#details-archive')) $('#details-archive').hidden = !writer;
    state.meta.loaded = false;
    showView('dashboard');
    loadDocuments();
    loadSummary();
    defer(() => { loadFiltersMeta(); loadOrgCache(); loadNotifications(); loadDashboard(); loadProfileRefresh(); });
  }

  function setSidebarOpen(open) {
    const sidebar = $('#sidebar');
    if (sidebar) sidebar.classList.toggle('open', open);
    const overlay = $('#sidebar-overlay');
    if (overlay) overlay.hidden = !open;
    const more = $('#mobile-more');
    if (more && typeof more.setAttribute === 'function') more.setAttribute('aria-expanded', open ? 'true' : 'false');
    if (document.body && document.body.classList) document.body.classList.toggle('sidebar-open', open);
  }

  function showView(view) {
    if (!state.user) return;
    if (view === 'users' && !isAdmin()) view = 'dashboard';
    if (!VIEW_ELEMENTS[view]) view = 'dashboard';
    state.view = view;
    ALL_VIEW_IDS.forEach(selector => {
      const element = $(selector);
      if (element) element.hidden = !VIEW_ELEMENTS[view].includes(selector);
    });
    Object.entries({ dashboard: '#nav-dashboard', documents: '#nav-documents', incoming: '#nav-incoming', outgoing: '#nav-outgoing', contracts: '#nav-contracts', approvals: '#nav-approvals', archive: '#nav-archive', org: '#nav-org', users: '#nav-users', analytics: '#nav-analytics', settings: '#nav-settings' }).forEach(([key, selector]) => {
      const element = $(selector);
      if (element) element.classList.toggle('active', key === view);
    });
    qsa(document, '[data-mobile-nav]').forEach(item => {
      const targets = String(item.dataset.mobileNav || '').split(/\s+/);
      const active = targets.includes(view) || (targets.includes('incoming') && (view === 'incoming' || view === 'outgoing'));
      item.classList.toggle('active', active);
      if (typeof item.setAttribute === 'function') {
        if (active) item.setAttribute('aria-current', 'page');
        else item.removeAttribute('aria-current');
      }
    });
    $('#breadcrumb-current').textContent = VIEW_TITLES[view] || 'Обзор';
    setSidebarOpen(false);
  }

  function navigate(view) {
    if (!state.user) return;
    showView(view);
    if (view === 'dashboard') {
      loadDocuments(); loadSummary();
      defer(() => { loadDashboard(); loadNotifications(); loadFiltersMeta(); });
    } else if (view === 'documents') {
      loadDocuments(); loadSummary();
      defer(() => { loadFiltersMeta(); loadDashboard(); });
    } else if (view === 'incoming' || view === 'outgoing') {
      openCorrespondenceView(view);
    } else if (view === 'contracts') {
      loadContractFilters();
      loadContracts();
    } else if (view === 'approvals') {
      loadApprovals();
      defer(() => loadOrgCache());
    } else if (view === 'archive') {
      loadArchive();
    } else if (view === 'org') {
      loadOrg();
      defer(() => loadOrgCache());
    } else if (view === 'users') {
      loadUsers();
      defer(() => { loadOrgCache(); loadFiltersMeta(); });
    } else if (view === 'analytics') {
      loadAnalyticsMeta();
      loadAnalytics();
    } else if (view === 'settings') {
      loadSettings();
      defer(() => loadSettingsSystem());
    }
  }

  $('#login-form').addEventListener('submit', async event => {
    event.preventDefault();
    const username = $('#login-username').value.trim();
    const password = $('#login-password').value;
    const error = $('#login-error');
    if (!username || !password) {
      error.textContent = 'Введите логин и пароль.';
      error.hidden = false;
      return;
    }
    const submit = $('#login-submit');
    submit.disabled = true;
    submit.textContent = 'Вход…';
    error.hidden = true;
    try {
      // Токен из ответа Web не сохраняет: сессия живёт в HttpOnly-cookie.
      const payload = await DocumentApi.login(username, password);
      $('#login-password').value = '';
      enterApp(payload.user, payload.profile);
    } catch (requestError) {
      error.textContent = requestError.message;
      error.hidden = false;
      $('#login-password').value = '';
      $('#login-password').focus();
    } finally {
      submit.disabled = false;
      submit.textContent = 'Войти';
    }
  });

  $('#logout-button').addEventListener('click', async () => {
    if (!window.confirm('Выйти из системы?')) return;
    const button = $('#logout-button');
    button.disabled = true;
    try {
      await DocumentApi.logout();
    } catch (_) {
      // Даже если сервер недоступен, локально завершаем сеанс.
    } finally {
      button.disabled = false;
      showLogin();
      showToast('Вы вышли из системы.');
    }
  });

  window.addEventListener('dm:unauthorized', event => {
    const generation = event?.detail?.generation;
    if (typeof generation === 'number'
      && typeof DocumentApi.authGeneration === 'function'
      && generation !== DocumentApi.authGeneration()) return;
    if (state.user) showLogin('Сессия истекла или была отозвана. Войдите снова.');
  });

  async function loadProfileRefresh() {
    if (!hasApi('me') || !state.user) return;
    try {
      const profile = await DocumentApi.me();
      if (!state.user || profile.id !== state.user.id) return;
      state.user = { ...state.user, ...profile };
      $('#user-name').textContent = state.user.display_name || state.user.full_name || state.user.username;
      $('#user-role').textContent = roleLabel(state.user.role);
    } catch (_) { /* профиль обновится при следующем входе */ }
  }

  // ------------------------------------------------------------------
  // Документы: сводка, фильтры, список
  // ------------------------------------------------------------------

  async function loadSummary() {
    const ticket = beginRequest('summary');
    try {
      const stats = await DocumentApi.stats();
      if (!isCurrentRequest(ticket)) return;
      let newCount = 0;
      let progressCount = 0;
      let doneCount = 0;
      (stats.status_counts || []).forEach(item => {
        const cls = statusClass(item.value);
        if (cls === 'status-new') newCount += item.count;
        else if (cls === 'status-progress') progressCount += item.count;
        else if (cls === 'status-done') doneCount += item.count;
      });
      $('#stat-total').textContent = stats.total;
      $('#stat-new').textContent = newCount;
      $('#stat-progress').textContent = progressCount;
      $('#stat-done').textContent = doneCount;
      fillOptions('#category-options', [...(stats.categories || [])]);
      fillOptions('#status-options', [...(stats.statuses || [])]);
    } catch (error) {
      if (!isCurrentRequest(ticket) || error.status === 401) return;
      setConnection(false, 'Сервер недоступен');
    }
  }

  function documentQuery(extra = {}) {
    const params = {
      search: state.search,
      category: state.category,
      status: state.status,
      author: state.filters.author,
      editor: state.filters.editor,
      branch_id: state.filters.branch_id,
      department_id: state.filters.department_id,
      document_type: state.filters.document_type,
      date_from: state.filters.date_from,
      date_to: state.filters.date_to,
      updated_from: state.filters.updated_from,
      updated_to: state.filters.updated_to,
      sort_by: state.sortBy,
      sort_dir: state.sortDir,
      limit: state.pageSize,
      offset: state.page * state.pageSize,
      ...extra
    };
    return params;
  }

  async function loadDocuments() {
    const ticket = beginRequest('documents');
    const body = $('#documents-body');
    body.innerHTML = '<tr><td colspan="8" class="loading-cell"><span class="spinner"></span> Загружаем документы…</td></tr>';
    try {
      const result = await DocumentApi.list(documentQuery());
      if (!isCurrentRequest(ticket)) return;
      state.documents = result.items || [];
      state.total = result.total || 0;
      renderRows();
      renderPagination();
      setConnection(true);
    } catch (error) {
      if (!isCurrentRequest(ticket) || error.status === 401) return;
      body.innerHTML = `<tr><td colspan="8" class="empty-cell"><strong>Не удалось загрузить документы</strong><span>${escapeHtml(error.message)}</span></td></tr>`;
      $('#result-count').textContent = 'Ошибка загрузки';
      $('#page-summary').textContent = 'Нет данных';
      $('#page-number').textContent = '—';
      setConnection(false, 'Сервер недоступен');
    }
  }

  function renderRows() {
    const body = $('#documents-body');
    $('#result-count').textContent = `${state.total} ${plural(state.total, 'документ', 'документа', 'документов')}`;
    renderActiveFilters();
    if (!state.documents.length) {
      body.innerHTML = '<tr><td colspan="8" class="empty-cell"><strong>Документы не найдены</strong><span>Измените поисковый запрос или сбросьте фильтры.</span></td></tr>';
      return;
    }
    const writer = canWrite();
    body.innerHTML = state.documents.map(item => {
      const place = [item.branch_name, item.department_name].filter(Boolean).join(' / ') || '—';
      return `
      <tr>
        <td><span class="id-text">#${item.id}</span></td>
        <td><div class="document-title"><span class="file-icon">▧</span><span><strong translate="no">${escapeHtml(item.title)}</strong><small${item.description ? ' translate="no"' : ''}>${escapeHtml(item.description || 'Описание не указано')}</small></span></div></td>
        <td><span class="category-pill" translate="no">${escapeHtml(item.category)}</span>${item.document_type ? `<br><small class="muted">${escapeHtml(item.document_type)}</small>` : ''}</td>
        <td>${place === '—' ? place : `<span translate="no">${escapeHtml(place)}</span>`}</td>
        <td>${escapeHtml(formatDate(item.date))}</td>
        <td>${statusPill(item.status)}</td>
        <td><span translate="no">${escapeHtml(item.created_by || '—')}</span></td>
        <td><div class="row-actions">
          <button type="button" class="row-action" data-action="view" data-id="${item.id}" title="Просмотреть" aria-label="Просмотреть">⌕</button>
          ${writer ? `<button type="button" class="row-action" data-action="edit" data-id="${item.id}" title="Редактировать" aria-label="Редактировать">✎</button><button type="button" class="row-action" data-action="archive" data-id="${item.id}" title="В архив" aria-label="В архив">▣</button><button type="button" class="row-action delete" data-action="delete" data-id="${item.id}" title="Удалить" aria-label="Удалить">⌫</button>` : ''}
        </div></td>
      </tr>`;
    }).join('');
  }

  function renderPagination() {
    const pages = Math.max(1, Math.ceil(state.total / state.pageSize));
    const first = state.total ? state.page * state.pageSize + 1 : 0;
    const last = Math.min((state.page + 1) * state.pageSize, state.total);
    $('#page-summary').textContent = `Показано ${first}–${last} из ${state.total}`;
    $('#page-number').textContent = `${state.page + 1} / ${pages}`;
    $('#prev-page').disabled = state.page <= 0;
    $('#next-page').disabled = state.page + 1 >= pages;
  }

  function activeFilterEntries() {
    const entries = [];
    if (state.search) entries.push(['search', 'Поиск', state.search]);
    if (state.category) entries.push(['category', 'Категория', state.category]);
    if (state.status) entries.push(['status', 'Статус', state.status]);
    const labels = {
      author: 'Автор', editor: 'Редактор', branch_id: 'Филиал', department_id: 'Подразделение',
      document_type: 'Тип', date_from: 'Создан с', date_to: 'Создан по',
      updated_from: 'Изменён с', updated_to: 'Изменён по'
    };
    Object.entries(state.filters).forEach(([key, value]) => {
      if (!value) return;
      let shown = value;
      if (key === 'branch_id') shown = state.meta.branches.find(branch => String(branch.id) === String(value))?.name || value;
      if (key === 'department_id') shown = state.meta.departments.find(dept => String(dept.id) === String(value))?.name || value;
      entries.push([key, labels[key] || key, shown]);
    });
    return entries;
  }

  function renderActiveFilters() {
    const container = $('#active-filters');
    const entries = activeFilterEntries();
    container.hidden = !entries.length;
    if (!entries.length) { container.innerHTML = ''; return; }
    container.innerHTML = entries.map(([key, label, value]) => `<span class="active-filter-chip">${escapeHtml(label)}: <span translate="no">${escapeHtml(value)}</span><button type="button" data-remove-filter="${key}" aria-label="Убрать фильтр">×</button></span>`).join('')
      + '<button type="button" class="link-button" id="clear-all-filters">Сбросить всё</button>';
  }

  function removeFilter(key) {
    if (key === 'search') { state.search = ''; $('#search-input').value = ''; }
    else if (key === 'category') { state.category = ''; $('#category-filter').value = ''; }
    else if (key === 'status') { state.status = ''; $('#status-filter').value = ''; }
    else if (Object.prototype.hasOwnProperty.call(state.filters, key)) {
      state.filters[key] = '';
      const selector = { author: '#filter-author', editor: '#filter-editor', branch_id: '#filter-branch', department_id: '#filter-department', document_type: '#filter-type', date_from: '#filter-date-from', date_to: '#filter-date-to', updated_from: '#filter-updated-from', updated_to: '#filter-updated-to' }[key];
      if (selector && $(selector)) $(selector).value = '';
    }
    state.page = 0;
    loadDocuments();
  }

  function resetDocumentFilters() {
    state.search = state.category = state.status = '';
    state.filters = { author: '', editor: '', branch_id: '', department_id: '', document_type: '', date_from: '', date_to: '', updated_from: '', updated_to: '' };
    state.sortBy = 'id';
    state.sortDir = 'desc';
    state.page = 0;
    ['#search-input', '#category-filter', '#status-filter', '#filter-author', '#filter-editor', '#filter-branch', '#filter-department', '#filter-type', '#filter-date-from', '#filter-date-to', '#filter-updated-from', '#filter-updated-to'].forEach(selector => { if ($(selector)) $(selector).value = ''; });
    if ($('#sort-by')) $('#sort-by').value = 'id';
    if ($('#sort-dir')) $('#sort-dir').value = 'desc';
    if ($('#global-search')) $('#global-search').value = '';
    loadDocuments();
  }

  async function loadFiltersMeta() {
    if (!hasApi('documentFilters')) return;
    const ticket = beginRequest('filters');
    try {
      const options = await DocumentApi.documentFilters();
      if (!isCurrentRequest(ticket)) return;
      state.meta.categories = options.categories || [];
      state.meta.statuses = options.statuses || [];
      state.meta.types = options.document_types || [];
      state.meta.authors = options.authors || [];
      state.meta.editors = options.editors || [];
      state.meta.branches = options.branches || [];
      state.meta.departments = options.departments || [];
      state.meta.loaded = true;
      fillOptions('#category-options', state.meta.categories);
      fillOptions('#status-options', state.meta.statuses);
      fillSelect('#filter-author', state.meta.authors, 'Все авторы');
      fillSelect('#filter-editor', state.meta.editors, 'Все редакторы');
      fillSelect('#filter-type', state.meta.types, 'Все типы');
      applyMetaToSelects();
    } catch (_) { /* фильтры можно открыть позже */ }
  }

  function departmentOptionsFor(branchId) {
    const departments = state.meta.departments || [];
    if (!branchId) return departments;
    return departments.filter(dept => String(dept.branch_id) === String(branchId));
  }

  function applyMetaToSelects() {
    const branchOptions = (state.meta.branches || []).map(branch => ({ value: branch.id, label: branch.name }));
    const departmentOptions = (state.meta.departments || []).map(dept => ({ value: dept.id, label: dept.branch_name ? `${dept.branch_name} / ${dept.name}` : dept.name }));
    [['#filter-branch', 'Все филиалы'], ['#field-branch', 'Не указан'], ['#corr-field-branch', 'Не указан'], ['#contract-field-branch', 'Не указан'], ['#analytics-branch', 'Все филиалы']].forEach(([selector, placeholder]) => fillSelect(selector, branchOptions, placeholder));
    [['#filter-department', 'Все подразделения'], ['#field-department', 'Не указано'], ['#corr-field-department', 'Не указано'], ['#contract-field-department', 'Не указано'], ['#analytics-department', 'Все подразделения']].forEach(([selector, placeholder]) => fillSelect(selector, departmentOptions, placeholder));
    if ($('#filter-branch') && state.filters.branch_id) $('#filter-branch').value = state.filters.branch_id;
    if ($('#filter-department') && state.filters.department_id) $('#filter-department').value = state.filters.department_id;
  }

  // ------------------------------------------------------------------
  // Рабочее пространство (дашборд)
  // ------------------------------------------------------------------

  function renderBarChart(items, options = {}) {
    const data = (items || []).map(item => ({ label: String(item.label ?? item.value ?? '—'), count: Number(item.count ?? item.value2 ?? 0) }));
    if (!data.length) return '<div class="attachments-empty">Нет данных</div>';
    const max = Math.max(1, ...data.map(item => item.count));
    const width = 560;
    const rowHeight = 26;
    const height = data.length * rowHeight + 6;
    const labelWidth = 190;
    const barWidth = width - labelWidth - 54;
    const color = options.color || 'var(--blue)';
    const rows = data.slice(0, 12).map((item, index) => {
      const y = index * rowHeight + 4;
      const valueWidth = Math.max(3, Math.round((item.count / max) * barWidth));
      const label = item.label.length > 26 ? `${item.label.slice(0, 25)}…` : item.label;
      return `<g>
        <text x="0" y="${y + 13}" font-size="11" fill="var(--muted)">${escapeHtml(label)}</text>
        <rect x="${labelWidth}" y="${y + 3}" width="${barWidth}" height="12" rx="6" fill="var(--surface-3)"></rect>
        <rect x="${labelWidth}" y="${y + 3}" width="${valueWidth}" height="12" rx="6" fill="${color}"></rect>
        <text x="${width - 2}" y="${y + 13}" font-size="11" font-weight="700" text-anchor="end" fill="var(--ink)">${item.count}</text>
      </g>`;
    }).join('');
    return `<svg viewBox="0 0 ${width} ${height}" role="img" aria-label="${escapeHtml(options.title || 'Диаграмма')}">${rows}</svg>`;
  }

  function renderActivityChart(activity) {
    const days = activity || [];
    if (!days.length) return '<div class="attachments-empty">Нет данных</div>';
    const max = Math.max(1, ...days.map(day => day.count));
    const width = 560;
    const height = 150;
    const chartHeight = 104;
    const gap = 5;
    const barWidth = (width - gap * (days.length - 1)) / days.length;
    const bars = days.map((day, index) => {
      const barHeight = Math.max(2, Math.round((day.count / max) * chartHeight));
      const x = index * (barWidth + gap);
      const y = chartHeight - barHeight + 14;
      const label = day.date ? day.date.slice(8, 10) + '.' + day.date.slice(5, 7) : '';
      return `<g>
        <title>${escapeHtml(day.date)}: ${day.count}</title>
        <rect x="${x.toFixed(1)}" y="${y}" width="${barWidth.toFixed(1)}" height="${barHeight}" rx="4" fill="var(--blue)" opacity="${0.55 + 0.45 * (day.count / max)}"></rect>
        <text x="${(x + barWidth / 2).toFixed(1)}" y="${chartHeight + 32}" font-size="9" text-anchor="middle" fill="var(--muted)">${escapeHtml(label)}</text>
      </g>`;
    }).join('');
    return `<svg viewBox="0 0 ${width} ${height}" role="img" aria-label="График активности">${bars}</svg>`;
  }

  function renderMonthlyChart(monthly) {
    const months = monthly || [];
    if (!months.length) return '<div class="attachments-empty">Нет данных за период</div>';
    const series = [
      { key: 'documents', label: 'Документы', color: 'var(--blue)' },
      { key: 'incoming', label: 'Входящие', color: 'var(--green)' },
      { key: 'outgoing', label: 'Исходящие', color: 'var(--violet)' },
      { key: 'contracts', label: 'Договоры', color: 'var(--amber)' }
    ];
    const max = Math.max(1, ...months.flatMap(month => series.map(item => Number(month[item.key]) || 0)));
    const width = 620;
    const height = 230;
    const chartHeight = 165;
    const groupWidth = width / months.length;
    const barWidth = Math.max(4, Math.min(14, (groupWidth - 12) / series.length));
    const bars = months.map((month, monthIndex) => {
      const groupX = monthIndex * groupWidth + (groupWidth - barWidth * series.length) / 2;
      const label = String(month.month || '').slice(0, 7);
      return `<g>
        ${series.map((item, index) => {
          const value = Number(month[item.key]) || 0;
          const barHeight = Math.round((value / max) * chartHeight);
          return `<rect x="${(groupX + index * barWidth).toFixed(1)}" y="${(chartHeight - barHeight + 18).toFixed(1)}" width="${(barWidth - 1.5).toFixed(1)}" height="${barHeight}" rx="3" fill="${item.color}"><title>${escapeHtml(label)} · ${item.label}: ${value}</title></rect>`;
        }).join('')}
        <text x="${(groupX + (barWidth * series.length) / 2).toFixed(1)}" y="${height - 14}" font-size="9" text-anchor="middle" fill="var(--muted)">${escapeHtml(label)}</text>
      </g>`;
    }).join('');
    const legend = series.map(item => `<span class="info-pill"><i style="display:inline-block;width:8px;height:8px;border-radius:2px;background:${item.color}"></i>${item.label}</span>`).join('');
    return `<div style="width:100%"><div class="branch-meta" style="margin-bottom:8px">${legend}</div><svg viewBox="0 0 ${width} ${height}" role="img" aria-label="Динамика по месяцам">${bars}</svg></div>`;
  }

  async function loadDashboard() {
    if (!hasApi('dashboard')) return;
    const ticket = beginRequest('dashboard');
    try {
      const data = await DocumentApi.dashboard();
      if (!isCurrentRequest(ticket)) return;
      const counts = data.counts || {};
      $('#stat-total').textContent = counts.total ?? '—';
      if ($('#stat-active')) $('#stat-active').textContent = counts.active ?? '—';
      if ($('#stat-approval')) $('#stat-approval').textContent = counts.on_approval ?? '—';
      if ($('#stat-archived')) $('#stat-archived').textContent = counts.archived ?? '—';
      const pending = Number(counts.my_pending_approvals) || 0;
      ['#nav-approvals-badge', '#mobile-approvals-badge'].forEach(selector => {
        const badge = $(selector);
        if (!badge) return;
        badge.hidden = pending <= 0;
        badge.textContent = pending;
      });
      const activity = data.activity || [];
      const totalActivity = activity.reduce((sum, item) => sum + (Number(item.count) || 0), 0);
      if ($('#activity-total')) $('#activity-total').textContent = `Действий: ${totalActivity}`;
      $('#dashboard-activity-chart').innerHTML = renderActivityChart(activity);
      $('#dashboard-category-chart').innerHTML = renderBarChart(data.by_category || data.category_counts || [], { title: 'Категории документов', color: 'var(--violet)' });
      const events = data.important_events || [];
      $('#dashboard-events').innerHTML = events.length ? events.map(item => `
        <div class="activity-item"><span class="activity-icon ${item.kind === 'contract' ? 'contract' : 'correspondence'}">${item.kind === 'contract' ? '§' : '✉'}</span>
        <div class="activity-body"><strong>${escapeHtml(item.title)}</strong><span translate="no">${escapeHtml(item.message || '')}</span></div></div>`).join('') : '<div class="attachments-empty">Важных событий нет.</div>';
      const actions = data.recent_actions || [];
      $('#dashboard-actions').innerHTML = actions.length ? actions.map(item => `
        <div class="activity-item"><span class="activity-icon ok">✎</span>
        <div class="activity-body"><strong>${escapeHtml(item.document_title || 'Документ')}</strong><span>${escapeHtml(item.actor || 'Система')}: ${escapeHtml(item.details || item.action)}</span><time>${escapeHtml(formatDateTime(item.created_at))}</time></div></div>`).join('') : '<div class="attachments-empty">Действий пока нет.</div>';
      const recent = data.recent_documents || [];
      const documentsBody = $('#dashboard-documents');
      documentsBody.innerHTML = recent.length ? recent.map(item => `
        <tr>
          <td><button type="button" class="link-button" data-dashboard-view="${item.id}" translate="no">${escapeHtml(item.title)}</button></td>
          <td><span class="category-pill" translate="no">${escapeHtml(item.category)}</span></td>
          <td>${item.branch_name ? `<span translate="no">${escapeHtml(item.branch_name)}</span>` : '—'}</td>
          <td>${escapeHtml(formatDate(item.date))}</td>
          <td>${statusPill(item.status)}</td>
        </tr>`).join('') : '<tr><td colspan="5" class="empty-cell"><strong>Документов пока нет</strong><span>Добавьте первый документ.</span></td></tr>';
      if (data.notifications) {
        state.notifications = data.notifications;
        renderNotifications(data.notifications);
      }
    } catch (error) {
      if (!isCurrentRequest(ticket) || error.status === 401) return;
      ['#dashboard-activity-chart', '#dashboard-category-chart'].forEach(selector => { if ($(selector)) $(selector).innerHTML = '<div class="attachments-empty error">Не удалось загрузить график</div>'; });
    }
  }

  // ------------------------------------------------------------------
  // Документы: CRUD, карточка, вложения, согласование
  // ------------------------------------------------------------------

  async function openForm(document = null) {
    if (!canWrite()) return;
    if (!state.meta.loaded) await loadFiltersMeta();
    $('#document-form').reset();
    $('#form-error').hidden = true;
    $('#document-id').value = document?.id ?? '';
    $('#form-eyebrow').textContent = document ? 'РЕДАКТИРОВАНИЕ ЗАПИСИ' : 'НОВАЯ ЗАПИСЬ';
    $('#form-title').textContent = document ? 'Редактировать документ' : 'Добавить документ';
    $('#save-document').textContent = document ? 'Сохранить изменения' : 'Сохранить документ';
    $('#field-title').value = document?.title ?? '';
    $('#field-category').value = document?.category ?? '';
    $('#field-date').value = document?.date ?? todayIso();
    $('#field-status').value = document?.status ?? 'Новый';
    $('#field-description').value = document?.description ?? '';
    if ($('#field-document-type')) $('#field-document-type').value = document?.document_type || 'Общее';
    applyMetaToSelects();
    const defaultBranch = document ? document.branch_id : (state.user?.branch_id ?? '');
    const defaultDept = document ? document.department_id : (state.user?.department_id ?? '');
    if ($('#field-branch')) $('#field-branch').value = defaultBranch ?? '';
    refreshDepartmentSelect('#field-branch', '#field-department');
    if ($('#field-department')) $('#field-department').value = defaultDept ?? '';
    if (!$('#document-dialog').open) $('#document-dialog').showModal();
  }

  function refreshDepartmentSelect(branchSelector, departmentSelector) {
    const branchSelect = $(branchSelector);
    const departmentSelect = $(departmentSelector);
    if (!branchSelect || !departmentSelect) return;
    const branchId = branchSelect.value;
    const options = departmentOptionsFor(branchId).map(dept => ({ value: dept.id, label: dept.branch_name && !branchId ? `${dept.branch_name} / ${dept.name}` : dept.name }));
    fillSelect(departmentSelector, options, departmentSelect.querySelector && departmentSelect.querySelector('option[value=""]') ? (departmentSelect.querySelector('option[value=""]').textContent || 'Не указано') : 'Не указано');
    if (branchId) departmentSelect.value = '';
    else departmentSelect.value = '';
  }

  async function deleteDocument(id) {
    if (!canWrite()) return;
    const item = state.documents.find(document => document.id === id);
    if (!window.confirm(`Удалить документ «${item?.title || `#${id}`}»? Это действие нельзя отменить.`)) return;
    try {
      await DocumentApi.remove(id);
      showToast('Документ удалён.');
      if (state.page > 0 && state.documents.length === 1) state.page--;
      await Promise.all([loadDocuments(), loadSummary()]);
      defer(loadDashboard);
    } catch (error) { if (error.status !== 401) showToast(error.message, true); }
  }

  async function archiveDocument(id) {
    if (!canWrite()) return;
    try {
      await DocumentApi.archive(id);
      showToast('Документ перемещён в архив.');
      await Promise.all([loadDocuments(), loadSummary()]);
      defer(loadDashboard);
    } catch (error) { if (error.status !== 401) showToast(error.message, true); }
  }

  function renderAttachments(items) {
    const list = $('#attachments-list');
    const count = $('#attachments-count');
    count.textContent = `${items.length} ${plural(items.length, 'файл', 'файла', 'файлов')}`;
    if (!items.length) {
      list.innerHTML = `<div class="attachments-empty">${canWrite() ? 'Вложений пока нет. Прикрепите первый файл.' : 'Вложений нет.'}</div>`;
      return;
    }
    const documentId = state.currentDocument?.id;
    const writer = canWrite();
    list.innerHTML = items.map(item => `
      <div class="attachment-row">
        <span class="attachment-icon">▧</span>
        <div class="attachment-info">
          <strong title="${escapeHtml(item.filename)}" translate="no">${escapeHtml(item.filename)}</strong>
          <small>${escapeHtml(formatFileSize(item.size_bytes))} · ${escapeHtml(item.uploaded_by || '—')} · ${escapeHtml(formatDateTime(item.uploaded_at))}</small>
        </div>
        <div class="attachment-actions">
          <a class="attachment-download" href="${escapeHtml(DocumentApi.attachmentDownloadUrl(documentId, item.id))}" download="${escapeHtml(item.filename)}">Скачать</a>
          ${writer ? `<button type="button" class="row-action delete" data-attachment-delete="${item.id}" title="Удалить вложение" aria-label="Удалить вложение">⌫</button>` : ''}
        </div>
        ${/\.(pdf|png|jpe?g|gif|webp)$/i.test(item.filename) ? `<details class="ocr"><summary>Распознанный текст</summary>
          ${item.ocr_text ? `<pre translate="no">${escapeHtml(item.ocr_text)}</pre>` : `<p>${item.ocr_status === 'error' ? 'Ошибка распознавания' : item.ocr_status === 'empty' ? 'Текст не найден' : 'Текст ещё не распознан'}</p>`}
          ${writer ? `<button type="button" class="button button-quiet small-button" data-attachment-ocr="${item.id}">Распознать заново</button>` : ''}
        </details>` : ''}
      </div>`).join('');
  }

  async function loadAttachments(documentId) {
    const ticket = beginRequest('attachments');
    try {
      const items = await DocumentApi.listAttachments(documentId);
      if (!isCurrentRequest(ticket) || state.currentDocument?.id !== documentId) return;
      state.currentAttachments = items;
      renderAttachments(items);
    } catch (error) {
      if (!isCurrentRequest(ticket) || error.status === 401 || state.currentDocument?.id !== documentId) return;
      state.currentAttachments = [];
      $('#attachments-count').textContent = 'Ошибка';
      $('#attachments-list').innerHTML = `<div class="attachments-empty error">${escapeHtml(error.message)}</div>`;
    }
  }

  async function showDetails(id) {
    const ticket = beginRequest('details');
    try {
      const item = await DocumentApi.get(id);
      if (!isCurrentRequest(ticket)) return;
      state.currentDocument = item;
      state.currentAttachments = [];
      state.currentApproval = null;
      $('#details-edit').hidden = !canWrite();
      if ($('#details-archive')) {
        $('#details-archive').hidden = !canWrite();
        $('#details-archive').textContent = item.archived_at ? 'Восстановить' : 'В архив';
        $('#details-archive').dataset.archived = item.archived_at ? '1' : '0';
      }
      $('#attachment-upload').hidden = !canWrite();
      $('#attachment-file').value = '';
      $('#attachment-error').hidden = true;
      $('#attachments-count').textContent = '…';
      $('#attachments-list').innerHTML = '<div class="attachments-empty"><span class="spinner"></span> Загружаем вложения…</div>';
      if ($('#details-approval-info')) $('#details-approval-info').innerHTML = '<div class="attachments-empty">Проверяем маршрут…</div>';
      if ($('#details-decision')) $('#details-decision').hidden = true;
      if ($('#details-approve-start')) $('#details-approve-start').hidden = !canWrite() || Boolean(item.archived_at);
      if ($('#details-history')) $('#details-history').innerHTML = '<div class="attachments-empty">Загрузка…</div>';
      const place = [item.branch_name, item.department_name].filter(Boolean).join(' / ');
      const placeHtml = place ? `<span translate="no">${escapeHtml(place)}</span>` : 'Не указано';
      $('#details-content').innerHTML = `<div class="detail-grid">
        <div class="detail-item"><div class="detail-label">ID документа</div><div class="detail-value">#${item.id}</div></div>
        <div class="detail-item"><div class="detail-label">Дата</div><div class="detail-value">${escapeHtml(formatDate(item.date))}</div></div>
        <div class="detail-item full"><div class="detail-label">Название</div><div class="detail-value" translate="no">${escapeHtml(item.title)}</div></div>
        <div class="detail-item"><div class="detail-label">Категория</div><div class="detail-value" translate="no">${escapeHtml(item.category)}</div></div>
        <div class="detail-item"><div class="detail-label">Тип документа</div><div class="detail-value">${escapeHtml(item.document_type || 'Общее')}</div></div>
        <div class="detail-item"><div class="detail-label">Статус</div><div class="detail-value" id="details-status-cell">${statusPill(item.status)}</div></div>
        <div class="detail-item"><div class="detail-label">Филиал / подразделение</div><div class="detail-value">${placeHtml}</div></div>
        <div class="detail-item full"><div class="detail-label">Описание</div><div class="detail-value detail-description"${item.description ? ' translate="no"' : ''}>${escapeHtml(item.description || 'Описание не указано')}</div></div>
        <details class="detail-item full history"><summary>История изменений</summary>
          <p>Создал: <b translate="no">${escapeHtml(item.created_by || '—')}</b> · ${escapeHtml(formatDateTime(item.created_at))}</p>
          <p>Последнее изменение: <b translate="no">${escapeHtml(item.updated_by || '—')}</b> · ${escapeHtml(formatDateTime(item.updated_at))}</p>
        </details>
      </div>`;
      if (!$('#details-dialog').open) $('#details-dialog').showModal();
      await loadAttachments(id);
      defer(() => { loadDocumentApproval(id); loadDocumentHistory(id); });
    } catch (error) {
      if (!isCurrentRequest(ticket) || error.status === 401) return;
      showToast(error.message, true);
    }
  }

  async function loadDocumentHistory(id) {
    if (!hasApi('history')) return;
    try {
      const events = await DocumentApi.history(id);
      if (state.currentDocument?.id !== id || !$('#details-history')) return;
      state.currentHistory = events;
      $('#details-history').innerHTML = events.length ? events.map(event => `<div class="history-item"><span>${escapeHtml(event.actor || 'Система')}: ${escapeHtml(event.details || event.action)}</span><span>${escapeHtml(formatDateTime(event.created_at))}</span></div>`).join('') : '<div class="attachments-empty">Событий пока нет.</div>';
    } catch (_) { /* история необязательна для карточки */ }
  }

  function renderApprovalInfo(approval) {
    const info = $('#details-approval-info');
    const decision = $('#details-decision');
    const startButton = $('#details-approve-start');
    if (!approval) {
      info.innerHTML = '<div class="attachments-empty">Маршрут не создан.</div>';
      decision.hidden = true;
      if (startButton) startButton.hidden = !canWrite();
      return;
    }
    state.currentApproval = approval;
    const stepLabels = { waiting: 'Ожидает', active: 'Текущий этап', approved: 'Одобрено', rejected: 'Отклонено', returned: 'На доработке', skipped: 'Пропущено' };
    info.innerHTML = `<div class="steps-list">${(approval.steps || []).map(step => `<div class="step-row ${escapeHtml(step.status)}"><span class="step-num">${step.step_order}</span><div><strong translate="no">${escapeHtml(step.approver_username)}</strong><br><small class="muted">${escapeHtml(stepLabels[step.status] || step.status)}${step.decided_at ? ` · ${escapeHtml(formatDateTime(step.decided_at))}` : ''}</small></div><span class="step-comment" translate="no">${escapeHtml(step.comment || '')}</span></div>`).join('')}</div>`;
    const canDecide = approval.status === 'in_progress' && (approval.steps || []).some(step => step.status === 'active' && state.user && step.approver_id === state.user.id);
    decision.hidden = !canDecide;
    if (startButton) startButton.hidden = !canWrite() || Boolean(state.currentDocument?.archived_at) || approval.status === 'in_progress';
  }

  async function loadDocumentApproval(id) {
    if (!hasApi('documentApprovals')) return;
    try {
      const result = await DocumentApi.documentApprovals(id);
      if (state.currentDocument?.id !== id) return;
      const items = result.items || [];
      const latest = items.length ? await DocumentApi.approval(items[0].id) : null;
      if (state.currentDocument?.id !== id) return;
      renderApprovalInfo(latest);
    } catch (_) { /* маршрут может отсутствовать */ }
  }

  async function decideCurrentApproval(decision) {
    if (!state.currentApproval) return;
    const commentElement = $('#approval-decision-comment');
    const comment = commentElement ? commentElement.value.trim() : '';
    if ((decision === 'reject' || decision === 'return') && !comment) {
      showToast('Для отклонения или возврата на доработку нужен комментарий.', true);
      return;
    }
    try {
      const updated = await DocumentApi.decideApproval(state.currentApproval.id, { decision, comment });
      if (commentElement) commentElement.value = '';
      showToast(decision === 'approve' ? 'Документ одобрен.' : decision === 'reject' ? 'Документ отклонён.' : 'Документ возвращён на доработку.');
      state.currentApproval = updated;
      renderApprovalInfo(updated);
      if (state.currentDocument) {
        const docId = state.currentDocument.id;
        await loadDocumentApproval(docId);
        defer(async () => {
          try {
            const refreshed = await DocumentApi.get(docId);
            if (state.currentDocument?.id === docId) {
              state.currentDocument = refreshed;
              if ($('#details-status-cell')) $('#details-status-cell').innerHTML = statusPill(refreshed.status);
            }
            loadDocumentHistory(docId);
          } catch (_) { /* обновлено в фоне */ }
        });
      }
      loadDocuments(); loadSummary();
      defer(() => { loadDashboard(); loadNotifications(); });
    } catch (error) { if (error.status !== 401) showToast(error.message, true); }
  }

  async function openApprovalForm() {
    if (!state.currentDocument || !canWrite()) return;
    $('#approval-form').reset();
    $('#approval-form-error').hidden = true;
    $('#approval-document-id').value = state.currentDocument.id;
    $('#approval-document-title').textContent = state.currentDocument.title;
    const container = $('#approval-approvers');
    container.innerHTML = '<div class="attachments-empty"><span class="spinner"></span> Загрузка сотрудников…</div>';
    $('#approval-dialog').showModal();
    try {
      const org = await getOrg(true);
      const employees = (org.employees || []).filter(employee => employee.id !== state.user.id);
      container.innerHTML = employees.length ? employees.map(employee => `<label class="approver-option"><input type="checkbox" value="${employee.id}"><span><strong translate="no">${escapeHtml(employee.display_name || employee.username)}</strong><br><small class="muted">${escapeHtml(roleLabel(employee.role))}${employee.department_name ? ` · ${escapeHtml(employee.department_name)}` : ''}</small></span></label>`).join('') : '<div class="attachments-empty">Нет доступных согласующих.</div>';
    } catch (error) {
      container.innerHTML = `<div class="attachments-empty error">${escapeHtml(error.message)}</div>`;
    }
  }

  async function uploadAttachment() {
    if (!canWrite() || !state.currentDocument) return;
    const input = $('#attachment-file');
    const file = input.files && input.files[0];
    const error = $('#attachment-error');
    error.hidden = true;
    if (!file) {
      error.textContent = 'Выберите файл для загрузки.';
      error.hidden = false;
      return;
    }
    const lowerName = file.name.toLowerCase();
    if (!ALLOWED_ATTACHMENT_EXTENSIONS.some(extension => lowerName.endsWith(extension))) {
      error.textContent = 'Недопустимый тип файла. Разрешены документы и изображения из списка.';
      error.hidden = false;
      return;
    }
    if (!file.size) {
      error.textContent = 'Пустой файл загружать нельзя.';
      error.hidden = false;
      return;
    }
    if (file.size > ATTACHMENT_MAX_BYTES) {
      error.textContent = 'Файл превышает лимит 10 МБ.';
      error.hidden = false;
      return;
    }
    const button = $('#attachment-upload-button');
    button.disabled = true;
    button.textContent = 'Загрузка…';
    const documentId = state.currentDocument.id;
    try {
      const created = await DocumentApi.uploadAttachment(documentId, file);
      input.value = '';
      showToast(`Файл «${created.filename}» загружен.`);
      await loadAttachments(documentId);
      defer(loadDocumentHistory.bind(null, documentId));
    } catch (requestError) {
      if (requestError.status === 401) return;
      error.textContent = requestError.message;
      error.hidden = false;
    } finally {
      button.disabled = false;
      button.textContent = 'Загрузить';
    }
  }

  async function deleteAttachment(attachmentId) {
    if (!canWrite() || !state.currentDocument) return;
    const item = state.currentAttachments.find(attachment => attachment.id === attachmentId);
    if (!window.confirm(`Удалить вложение «${item?.filename || `#${attachmentId}`}»?`)) return;
    const documentId = state.currentDocument.id;
    try {
      await DocumentApi.deleteAttachment(documentId, attachmentId);
      showToast('Вложение удалено.');
      await loadAttachments(documentId);
    } catch (error) { if (error.status !== 401) showToast(error.message, true); }
  }

  // ------------------------------------------------------------------
  // Пользователи
  // ------------------------------------------------------------------

  async function loadUsers() {
    const ticket = beginRequest('users');
    const body = $('#users-body');
    body.innerHTML = '<tr><td colspan="6" class="loading-cell"><span class="spinner"></span> Загружаем пользователей…</td></tr>';
    try {
      const users = await DocumentApi.listUsers();
      if (!isCurrentRequest(ticket)) return;
      state.users = users || [];
      if (!users.length) {
        body.innerHTML = '<tr><td colspan="6" class="empty-cell"><strong>Пользователей нет</strong><span>Добавьте первую учётную запись.</span></td></tr>';
        return;
      }
      body.innerHTML = users.map(user => {
        const self = user.id === state.user.id;
        const options = [
          ['admin', 'admin — полный доступ'],
          ['editor', 'editor — редактирование'],
          ['viewer', 'viewer — просмотр']
        ].map(([value, label]) => `<option value="${value}"${user.role === value ? ' selected' : ''}>${label}</option>`).join('');
        const place = [user.branch_name, user.department_name].filter(Boolean).join(' / ') || '—';
        const person = [user.full_name, user.position].filter(Boolean).join(' · ') || '—';
        return `
          <tr>
            <td><span class="id-text">#${user.id}</span></td>
            <td><div class="user-cell"><span class="avatar small">${escapeHtml(initials(user.username))}</span><span><strong translate="no">${escapeHtml(user.username)}</strong>${self ? '<small>это вы</small>' : ''}</span></div></td>
            <td><span translate="no">${escapeHtml(person)}</span></td>
            <td>${escapeHtml(place)}</td>
            <td><select class="role-select" data-role-select="${user.id}" aria-label="Роль пользователя ${escapeHtml(user.username)}"${self ? ' disabled' : ''}>${options}</select></td>
            <td><div class="user-actions">
              <button type="button" class="button button-quiet small-button" data-user-action="edit" data-id="${user.id}">Профиль</button>
              <button type="button" class="button button-quiet small-button" data-user-action="revoke" data-id="${user.id}"${self ? ' disabled' : ''}>Сессии</button>
              <button type="button" class="row-action delete" data-user-action="delete" data-id="${user.id}" title="Удалить" aria-label="Удалить"${self ? ' disabled' : ''}>⌫</button>
            </div></td>
          </tr>`;
      }).join('');
    } catch (error) {
      if (!isCurrentRequest(ticket) || error.status === 401) return;
      body.innerHTML = `<tr><td colspan="6" class="empty-cell"><strong>Не удалось загрузить пользователей</strong><span>${escapeHtml(error.message)}</span></td></tr>`;
    }
  }

  async function openUserForm() {
    if (!isAdmin()) return;
    $('#user-form').reset();
    $('#user-form-error').hidden = true;
    await ensureOrgAndMeta();
    fillSelect('#user-branch', (state.meta.branches || []).map(branch => ({ value: branch.id, label: branch.name })), 'Не указан');
    fillSelect('#user-department', (state.meta.departments || []).map(dept => ({ value: dept.id, label: dept.branch_name ? `${dept.branch_name} / ${dept.name}` : dept.name })), 'Не указано');
    $('#user-dialog').showModal();
    $('#user-username').focus();
  }

  function openUserEdit(user) {
    if (!isAdmin() || !user) return;
    $('#user-edit-form').reset();
    $('#user-edit-error').hidden = true;
    $('#user-edit-id').value = user.id;
    $('#user-edit-title').textContent = user.username;
    $('#user-edit-full-name').value = user.full_name || '';
    $('#user-edit-position').value = user.position || '';
    $('#user-edit-role').value = user.role;
    fillSelect('#user-edit-branch', (state.meta.branches || []).map(branch => ({ value: branch.id, label: branch.name })), 'Не указан');
    fillSelect('#user-edit-department', (state.meta.departments || []).map(dept => ({ value: dept.id, label: dept.branch_name ? `${dept.branch_name} / ${dept.name}` : dept.name })), 'Не указано');
    $('#user-edit-branch').value = user.branch_id ?? '';
    refreshDepartmentSelect('#user-edit-branch', '#user-edit-department');
    $('#user-edit-department').value = user.department_id ?? '';
    $('#user-edit-role').disabled = user.id === state.user.id;
    $('#user-edit-dialog').showModal();
  }

  // ------------------------------------------------------------------
  // Корреспонденция
  // ------------------------------------------------------------------

  function openCorrespondenceView(kind) {
    const nextKind = kind === 'outgoing' ? 'outgoing' : 'incoming';
    if (state.corr.kind !== nextKind) {
      state.corr.search = state.corr.status = state.corr.assignee = state.corr.date_from = state.corr.date_to = '';
      ['#corr-search', '#corr-status', '#corr-assignee', '#corr-date-from', '#corr-date-to'].forEach(selector => { if ($(selector)) $(selector).value = ''; });
    }
    state.corr.kind = nextKind;
    state.corr.page = 0;
    const incoming = state.corr.kind === 'incoming';
    $('#correspondence-title').textContent = incoming ? 'Входящая корреспонденция' : 'Исходящая корреспонденция';
    $('#correspondence-subtitle').textContent = incoming ? 'Регистрация входящих писем и контроль сроков ответа.' : 'Создание и учёт исходящих писем.';
    $('#add-correspondence-label').textContent = incoming ? 'Зарегистрировать письмо' : 'Создать письмо';
    $('#corr-panel-title').textContent = incoming ? 'Входящие письма' : 'Исходящие письма';
    fillSelect('#corr-status', state.corr.kind === 'incoming' ? INCOMING_STATUSES : OUTGOING_STATUSES, 'Все статусы');
    loadCorrespondenceFilters();
    loadCorrespondence();
  }

  async function loadCorrespondenceFilters() {
    if (!hasApi('correspondenceFilters')) return;
    try {
      const filters = await DocumentApi.correspondenceFilters({ kind: state.corr.kind });
      const statuses = filters.statuses && filters.statuses.length ? filters.statuses : (state.corr.kind === 'incoming' ? INCOMING_STATUSES : OUTGOING_STATUSES);
      fillSelect('#corr-status', statuses, 'Все статусы');
      const assignees = (filters.assignees || []).map(item => ({ value: item.username, label: item.display_name || item.username }));
      fillSelect('#corr-assignee', assignees, 'Все исполнители');
      state.corr.assigneeOptions = assignees;
      fillSelect('#corr-field-assignee', assignees, 'Не назначен');
      if (state.corr.status) $('#corr-status').value = state.corr.status;
      if (state.corr.assignee) $('#corr-assignee').value = state.corr.assignee;
    } catch (_) { /* фильтры необязательны */ }
  }

  async function loadCorrespondence() {
    if (!hasApi('correspondence')) return;
    const ticket = beginRequest('correspondence');
    const body = $('#correspondence-body');
    body.innerHTML = '<tr><td colspan="8" class="loading-cell"><span class="spinner"></span> Загружаем письма…</td></tr>';
    try {
      const result = await DocumentApi.correspondence({
        kind: state.corr.kind, search: state.corr.search, status: state.corr.status,
        assignee: state.corr.assignee, date_from: state.corr.date_from, date_to: state.corr.date_to,
        sort_by: state.corr.sortBy, sort_dir: state.corr.sortDir,
        limit: state.corr.pageSize, offset: state.corr.page * state.corr.pageSize
      });
      if (!isCurrentRequest(ticket)) return;
      state.corr.items = result.items || [];
      state.corr.total = result.total || 0;
      renderCorrespondence();
    } catch (error) {
      if (!isCurrentRequest(ticket) || error.status === 401) return;
      body.innerHTML = `<tr><td colspan="8" class="empty-cell"><strong>Не удалось загрузить письма</strong><span>${escapeHtml(error.message)}</span></td></tr>`;
    }
  }

  function renderCorrespondence() {
    const body = $('#correspondence-body');
    $('#corr-count').textContent = `${state.corr.total} ${plural(state.corr.total, 'письмо', 'письма', 'писем')}`;
    if (!state.corr.items.length) {
      body.innerHTML = '<tr><td colspan="8" class="empty-cell"><strong>Писем не найдено</strong><span>Измените фильтры или зарегистрируйте письмо.</span></td></tr>';
      renderSimplePagination('corr', state.corr);
      return;
    }
    const incoming = state.corr.kind === 'incoming';
    body.innerHTML = state.corr.items.map(item => {
      const partner = incoming ? (item.sender || '—') : (item.recipient || '—');
      const dateLabel = incoming ? formatDate(item.received_date) : formatDate(item.sent_date);
      const due = item.due_date ? `${escapeHtml(formatDate(item.due_date))}${item.is_overdue ? ' <span class="status-pill status-danger">Просрочено</span>' : ''}` : '—';
      return `
      <tr>
        <td><span class="id-text" translate="no">${escapeHtml(item.reg_number || `#${item.id}`)}</span></td>
        <td><div class="document-title"><span class="file-icon">✉</span><span><strong translate="no">${escapeHtml(item.subject)}</strong><small translate="no">${escapeHtml(item.summary || '')}</small></span></div></td>
        <td><span translate="no">${escapeHtml(partner)}</span></td>
        <td>${escapeHtml(dateLabel)}</td>
        <td><span translate="no">${escapeHtml(item.assignee || '—')}</span></td>
        <td>${due}</td>
        <td>${statusPill(item.status)}</td>
        <td><div class="row-actions">
          <button type="button" class="row-action" data-corr-action="view" data-id="${item.id}" title="Открыть карточку">⌕</button>
          ${canWrite() ? `<button type="button" class="row-action" data-corr-action="edit" data-id="${item.id}" title="Редактировать">✎</button><button type="button" class="row-action delete" data-corr-action="delete" data-id="${item.id}" title="Удалить">⌫</button>` : ''}
        </div></td>
      </tr>`;
    }).join('');
    renderSimplePagination('corr', state.corr);
  }

  function renderSimplePagination(prefix, scope) {
    const pages = Math.max(1, Math.ceil(scope.total / scope.pageSize));
    const first = scope.total ? scope.page * scope.pageSize + 1 : 0;
    const last = Math.min((scope.page + 1) * scope.pageSize, scope.total);
    const summary = $(`#${prefix}-page-summary`);
    if (summary) summary.textContent = `Показано ${first}–${last} из ${scope.total}`;
    if ($(`#${prefix}-page-number`)) $(`#${prefix}-page-number`).textContent = `${scope.page + 1} / ${pages}`;
    if ($(`#${prefix}-prev`)) $(`#${prefix}-prev`).disabled = scope.page <= 0;
    if ($(`#${prefix}-next`)) $(`#${prefix}-next`).disabled = scope.page + 1 >= pages;
  }

  async function openCorrespondenceForm(item = null) {
    if (!canWrite()) return;
    const kind = item?.kind || state.corr.kind;
    const incoming = kind === 'incoming';
    $('#correspondence-form').reset();
    $('#corr-form-error').hidden = true;
    $('#corr-id').value = item?.id ?? '';
    $('#corr-kind').value = kind;
    $('#corr-form-eyebrow').textContent = item ? 'РЕДАКТИРОВАНИЕ ПИСЬМА' : (incoming ? 'ВХОДЯЩЕЕ ПИСЬМО' : 'ИСХОДЯЩЕЕ ПИСЬМО');
    $('#corr-form-title').textContent = item ? `Письмо ${item.reg_number || ''}`.trim() : (incoming ? 'Зарегистрировать входящее письмо' : 'Создать исходящее письмо');
    $('#corr-date-received-wrap').hidden = !incoming;
    $('#corr-date-sent-wrap').hidden = incoming;
    if (!state.meta.loaded) loadFiltersMeta();
    await ensureOrgAndMeta();
    fillSelect('#corr-field-branch', (state.meta.branches || []).map(branch => ({ value: branch.id, label: branch.name })), 'Не указан');
    fillSelect('#corr-field-department', (state.meta.departments || []).map(dept => ({ value: dept.id, label: dept.branch_name ? `${dept.branch_name} / ${dept.name}` : dept.name })), 'Не указано');
    const baseStatuses = incoming ? INCOMING_STATUSES : OUTGOING_STATUSES;
    const statuses = item?.status && !baseStatuses.includes(item.status) ? [item.status, ...baseStatuses] : baseStatuses;
    fillSelect('#corr-field-status', statuses);
    const assignees = state.corr.assigneeOptions || (state.org?.employees || []).map(employee => ({ value: employee.username, label: employee.display_name || employee.username }));
    fillSelect('#corr-field-assignee', assignees, 'Не назначен');
    $('#corr-field-subject').value = item?.subject ?? '';
    $('#corr-field-sender').value = item?.sender ?? '';
    $('#corr-field-recipient').value = item?.recipient ?? '';
    $('#corr-field-received-date').value = item?.received_date || (incoming ? todayIso() : '');
    $('#corr-field-sent-date').value = item?.sent_date || '';
    $('#corr-field-due-date').value = item?.due_date || '';
    $('#corr-field-summary').value = item?.summary ?? '';
    const defaultBranch = item ? item.branch_id : (state.user?.branch_id ?? '');
    const defaultDept = item ? item.department_id : (state.user?.department_id ?? '');
    $('#corr-field-branch').value = defaultBranch ?? '';
    refreshDepartmentSelect('#corr-field-branch', '#corr-field-department');
    $('#corr-field-department').value = defaultDept ?? '';
    $('#corr-field-assignee').value = item?.assignee ?? '';
    const currentStatus = item?.status || (incoming ? 'Зарегистрировано' : 'Черновик');
    state.corr.editingStatus = currentStatus;
    $('#corr-field-status').value = currentStatus;
    $('#corr-form-title').dataset.id = item?.id ?? '';
    if (!$('#correspondence-dialog').open) $('#correspondence-dialog').showModal();
  }

  function renderEntityAttachments(listSelector, countSelector, items, urlBuilder, deleteAttr, kindLabel) {
    const list = $(listSelector);
    const count = $(countSelector);
    if (count) count.textContent = `${items.length} ${plural(items.length, 'файл', 'файла', 'файлов')}`;
    if (!list) return;
    if (!items.length) {
      list.innerHTML = `<div class="attachments-empty">${kindLabel || 'Вложений пока нет.'}</div>`;
      return;
    }
    const writer = canWrite();
    list.innerHTML = items.map(item => `
      <div class="attachment-row">
        <span class="attachment-icon">▧</span>
        <div class="attachment-info">
          <strong translate="no">${escapeHtml(item.filename)}</strong>
          <small>${escapeHtml(formatFileSize(item.size_bytes))} · ${escapeHtml(item.uploaded_by || '—')} · ${escapeHtml(formatDateTime(item.uploaded_at))}</small>
        </div>
        <div class="attachment-actions">
          <a class="attachment-download" href="${escapeHtml(urlBuilder(item.id))}" download="${escapeHtml(item.filename)}">Скачать</a>
          ${writer ? `<button type="button" class="row-action delete" ${deleteAttr}="${item.id}" title="Удалить вложение">⌫</button>` : ''}
        </div>
      </div>`).join('');
  }

  async function showCorrespondenceDetails(id) {
    if (!hasApi('correspondenceItem')) return;
    const ticket = beginRequest('corrDetails');
    try {
      const item = await DocumentApi.correspondenceItem(id);
      if (!isCurrentRequest(ticket)) return;
      state.corr.current = item;
      state.corr.attachments = item.attachments || [];
      const incoming = item.kind === 'incoming';
      const place = [item.branch_name, item.department_name].filter(Boolean).join(' / ');
      const placeHtml = place ? `<span translate="no">${escapeHtml(place)}</span>` : 'Не указано';
      $('#corr-details-content').innerHTML = `<div class="detail-grid">
        <div class="detail-item"><div class="detail-label">Регистрационный номер</div><div class="detail-value" translate="no">${escapeHtml(item.reg_number)}</div></div>
        <div class="detail-item"><div class="detail-label">Статус</div><div class="detail-value">${statusPill(item.status)}</div></div>
        <div class="detail-item full"><div class="detail-label">Тема</div><div class="detail-value" translate="no">${escapeHtml(item.subject)}</div></div>
        <div class="detail-item"><div class="detail-label">Отправитель</div><div class="detail-value" translate="no">${escapeHtml(item.sender || '—')}</div></div>
        <div class="detail-item"><div class="detail-label">Получатель</div><div class="detail-value" translate="no">${escapeHtml(item.recipient || '—')}</div></div>
        <div class="detail-item"><div class="detail-label">${incoming ? 'Дата поступления' : 'Дата отправки'}</div><div class="detail-value">${escapeHtml(formatDate(incoming ? item.received_date : item.sent_date))}</div></div>
        <div class="detail-item"><div class="detail-label">Срок ответа</div><div class="detail-value">${escapeHtml(formatDate(item.due_date))}${item.is_overdue ? ' <span class="status-pill status-danger">Просрочено</span>' : ''}</div></div>
        <div class="detail-item"><div class="detail-label">Исполнитель</div><div class="detail-value" translate="no">${escapeHtml(item.assignee || '—')}</div></div>
        <div class="detail-item"><div class="detail-label">Филиал / подразделение</div><div class="detail-value">${placeHtml}</div></div>
        <div class="detail-item full"><div class="detail-label">Краткое содержание</div><div class="detail-value detail-description" translate="no">${escapeHtml(item.summary || 'Не указано')}</div></div>
      </div>`;
      const statuses = incoming ? INCOMING_STATUSES : OUTGOING_STATUSES;
      const statusOptions = statuses.includes(item.status) ? statuses : [item.status, ...statuses];
      fillSelect('#corr-status-select', statusOptions);
      $('#corr-status-select').value = item.status;
      $('#corr-status-comment').value = '';
      const canChangeStatus = canWrite() || (state.user && item.assignee === state.user.username);
      $('#corr-status-form').hidden = !canChangeStatus;
      $('#corr-attachment-upload').hidden = !canWrite();
      $('#corr-edit-button').hidden = !canWrite();
      $('#corr-delete-button').hidden = !canWrite();
      renderEntityAttachments('#corr-attachments-list', '#corr-attachments-count', state.corr.attachments, attachmentId => DocumentApi.correspondenceAttachmentUrl(id, attachmentId), 'data-corr-attachment-delete', 'Вложений пока нет.');
      const events = item.events || [];
      $('#corr-events').innerHTML = events.length ? events.map(event => `<div class="activity-item"><span class="activity-icon ${event.action === 'status_changed' ? 'ok' : 'correspondence'}">${event.action === 'status_changed' ? '✓' : '✉'}</span><div class="activity-body"><strong>${escapeHtml(event.action === 'status_changed' ? `Статус: ${event.status}` : event.action === 'created' ? 'Письмо зарегистрировано' : event.action === 'updated' ? 'Данные обновлены' : event.action === 'attachment_added' ? 'Добавлено вложение' : event.action)}</strong><span translate="no">${escapeHtml(event.actor || 'Система')}${event.comment ? ` · ${escapeHtml(event.comment)}` : ''}</span><time>${escapeHtml(formatDateTime(event.created_at))}</time></div></div>`).join('') : '<div class="attachments-empty">Событий пока нет.</div>';
      $('#correspondence-details-dialog').showModal();
    } catch (error) { if (error.status !== 401) showToast(error.message, true); }
  }

  async function uploadCorrespondenceAttachment() {
    if (!canWrite() || !state.corr.current) return;
    const input = $('#corr-attachment-file');
    const file = input.files && input.files[0];
    const error = $('#corr-attachment-error');
    error.hidden = true;
    if (!file) { error.textContent = 'Выберите файл для загрузки.'; error.hidden = false; return; }
    if (!ALLOWED_ATTACHMENT_EXTENSIONS.some(extension => file.name.toLowerCase().endsWith(extension))) {
      error.textContent = 'Недопустимый тип файла.'; error.hidden = false; return;
    }
    if (!file.size) { error.textContent = 'Пустой файл загружать нельзя.'; error.hidden = false; return; }
    if (file.size > ATTACHMENT_MAX_BYTES) { error.textContent = 'Файл превышает лимит 10 МБ.'; error.hidden = false; return; }
    const button = $('#corr-attachment-upload-button');
    button.disabled = true; button.textContent = 'Загрузка…';
    try {
      await DocumentApi.uploadCorrespondenceAttachment(state.corr.current.id, file);
      input.value = '';
      showToast(`Файл «${file.name}» загружен.`);
      await showCorrespondenceDetails(state.corr.current.id);
    } catch (requestError) {
      if (requestError.status !== 401) { error.textContent = requestError.message; error.hidden = false; }
    } finally { button.disabled = false; button.textContent = 'Загрузить'; }
  }

  // ------------------------------------------------------------------
  // Договоры
  // ------------------------------------------------------------------

  function contractQuery() {
    return {
      search: state.contracts.search, status: state.contracts.status,
      counterparty: state.contracts.counterparty, responsible: state.contracts.responsible,
      expiring_days: (state.contracts.expiring && state.contracts.expiring !== 'expired') ? state.contracts.expiring : '',
      expired: state.contracts.expiring === 'expired' || state.contracts.overdueOnly ? true : '',
      sort_by: state.contracts.sortBy, sort_dir: state.contracts.sortDir,
      limit: state.contracts.pageSize, offset: state.contracts.page * state.contracts.pageSize
    };
  }

  async function loadContractFilters() {
    if (!hasApi('contractFilters')) return;
    try {
      const filters = await DocumentApi.contractFilters();
      fillSelect('#contract-status', filters.statuses || [], 'Все статусы');
      fillSelect('#contract-counterparty', filters.counterparties || [], 'Все контрагенты');
      const responsibles = (filters.responsibles_choices || []).map(item => ({ value: item.username, label: item.display_name || item.username }));
      fillSelect('#contract-responsible', responsibles, 'Все ответственные');
      fillSelect('#contract-field-responsible', responsibles, 'Не назначен');
      state.contracts.responsibleChoices = responsibles;
      if (state.contracts.status) $('#contract-status').value = state.contracts.status;
    } catch (_) { /* необязательно */ }
  }

  async function loadContracts() {
    if (!hasApi('contracts')) return;
    const ticket = beginRequest('contracts');
    const body = $('#contracts-body');
    body.innerHTML = '<tr><td colspan="9" class="loading-cell"><span class="spinner"></span> Загружаем договоры…</td></tr>';
    try {
      const result = await DocumentApi.contracts(contractQuery());
      if (!isCurrentRequest(ticket)) return;
      state.contracts.items = result.items || [];
      state.contracts.total = result.total || 0;
      renderContracts();
    } catch (error) {
      if (!isCurrentRequest(ticket) || error.status === 401) return;
      body.innerHTML = `<tr><td colspan="9" class="empty-cell"><strong>Не удалось загрузить договоры</strong><span>${escapeHtml(error.message)}</span></td></tr>`;
    }
  }

  function renderContracts() {
    const body = $('#contracts-body');
    $('#contracts-count').textContent = `${state.contracts.total} ${plural(state.contracts.total, 'договор', 'договора', 'договоров')}`;
    const expiringOnPage = state.contracts.items.filter(item => item.is_expiring || item.is_expired).length;
    if ($('#contracts-summary')) $('#contracts-summary').textContent = expiringOnPage ? `На странице требуют внимания по срокам: ${expiringOnPage}` : 'Учёт договоров, сроков действия и ответственных сотрудников.';
    if (!state.contracts.items.length) {
      body.innerHTML = '<tr><td colspan="9" class="empty-cell"><strong>Договоры не найдены</strong><span>Измените фильтры или добавьте договор.</span></td></tr>';
      renderSimplePagination('contracts', state.contracts);
      return;
    }
    body.innerHTML = state.contracts.items.map(item => {
      let deadline = escapeHtml(formatDate(item.end_date));
      if (item.is_expired) deadline += ' <span class="status-pill status-danger">Просрочен</span>';
      else if (item.is_expiring) deadline += ` <span class="status-pill status-progress">Истекает: ${item.days_left} дн.</span>`;
      return `
      <tr>
        <td><span class="id-text" translate="no">${escapeHtml(item.number)}</span></td>
        <td><div class="document-title"><span class="file-icon">§</span><span><strong translate="no">${escapeHtml(item.title)}</strong><small translate="no">${escapeHtml(item.branch_name || '')}</small></span></div></td>
        <td><span translate="no">${escapeHtml(item.counterparty)}</span></td>
        <td>${escapeHtml(formatDate(item.signed_date))}</td>
        <td>${deadline}</td>
        <td>${escapeHtml(formatAmount(item.amount, item.currency))}</td>
        <td><span translate="no">${escapeHtml(item.responsible || '—')}</span></td>
        <td>${statusPill(item.status)}</td>
        <td><div class="row-actions">
          <button type="button" class="row-action" data-contract-action="view" data-id="${item.id}" title="Открыть карточку">⌕</button>
          ${canWrite() ? `<button type="button" class="row-action" data-contract-action="edit" data-id="${item.id}" title="Редактировать">✎</button><button type="button" class="row-action delete" data-contract-action="delete" data-id="${item.id}" title="Удалить">⌫</button>` : ''}
        </div></td>
      </tr>`;
    }).join('');
    renderSimplePagination('contracts', state.contracts);
  }

  async function openContractForm(item = null) {
    if (!canWrite()) return;
    $('#contract-form').reset();
    $('#contract-form-error').hidden = true;
    $('#contract-id').value = item?.id ?? '';
    $('#contract-form-eyebrow').textContent = item ? 'РЕДАКТИРОВАНИЕ ДОГОВОРА' : 'НОВЫЙ ДОГОВОР';
    $('#contract-form-title').textContent = item ? `Договор ${item.number || ''}`.trim() : 'Добавить договор';
    await ensureOrgAndMeta();
    if (!state.contracts.responsibleChoices) await loadContractFilters();
    fillSelect('#contract-field-branch', (state.meta.branches || []).map(branch => ({ value: branch.id, label: branch.name })), 'Не указан');
    fillSelect('#contract-field-department', (state.meta.departments || []).map(dept => ({ value: dept.id, label: dept.branch_name ? `${dept.branch_name} / ${dept.name}` : dept.name })), 'Не указано');
    fillSelect('#contract-field-responsible', state.contracts.responsibleChoices || [], 'Не назначен');
    $('#contract-field-number').value = item?.number ?? '';
    $('#contract-field-title').value = item?.title ?? '';
    $('#contract-field-counterparty').value = item?.counterparty ?? '';
    $('#contract-field-signed-date').value = item?.signed_date || todayIso();
    $('#contract-field-end-date').value = item?.end_date || '';
    $('#contract-field-amount').value = item?.amount ?? '';
    $('#contract-field-currency').value = item?.currency || 'KZT';
    $('#contract-field-responsible').value = item?.responsible ?? '';
    $('#contract-field-status').value = item?.status || 'Действует';
    const defaultBranch = item ? item.branch_id : (state.user?.branch_id ?? '');
    const defaultDept = item ? item.department_id : (state.user?.department_id ?? '');
    $('#contract-field-branch').value = defaultBranch ?? '';
    refreshDepartmentSelect('#contract-field-branch', '#contract-field-department');
    $('#contract-field-department').value = defaultDept ?? '';
    $('#contract-field-description').value = item?.description ?? '';
    if (!$('#contract-dialog').open) $('#contract-dialog').showModal();
  }

  async function showContractDetails(id) {
    if (!hasApi('contractItem')) return;
    const ticket = beginRequest('contractDetails');
    try {
      const item = await DocumentApi.contractItem(id);
      if (!isCurrentRequest(ticket)) return;
      state.contracts.current = item;
      state.contracts.attachments = item.attachments || [];
      let deadline = escapeHtml(formatDate(item.end_date));
      if (item.is_expired) deadline += ' <span class="status-pill status-danger">Просрочен</span>';
      else if (item.is_expiring) deadline += ` <span class="status-pill status-progress">Истекает через ${item.days_left} дн.</span>`;
      const place = [item.branch_name, item.department_name].filter(Boolean).join(' / ');
      const placeHtml = place ? `<span translate="no">${escapeHtml(place)}</span>` : 'Не указано';
      $('#contract-details-content').innerHTML = `<div class="detail-grid">
        <div class="detail-item"><div class="detail-label">Номер договора</div><div class="detail-value" translate="no">${escapeHtml(item.number)}</div></div>
        <div class="detail-item"><div class="detail-label">Статус</div><div class="detail-value">${statusPill(item.status)}</div></div>
        <div class="detail-item full"><div class="detail-label">Название</div><div class="detail-value" translate="no">${escapeHtml(item.title)}</div></div>
        <div class="detail-item"><div class="detail-label">Контрагент</div><div class="detail-value" translate="no">${escapeHtml(item.counterparty)}</div></div>
        <div class="detail-item"><div class="detail-label">Ответственный</div><div class="detail-value" translate="no">${escapeHtml(item.responsible || '—')}</div></div>
        <div class="detail-item"><div class="detail-label">Дата заключения</div><div class="detail-value">${escapeHtml(formatDate(item.signed_date))}</div></div>
        <div class="detail-item"><div class="detail-label">Дата окончания</div><div class="detail-value">${deadline}</div></div>
        <div class="detail-item"><div class="detail-label">Сумма</div><div class="detail-value">${escapeHtml(formatAmount(item.amount, item.currency))}</div></div>
        <div class="detail-item"><div class="detail-label">Филиал / подразделение</div><div class="detail-value">${placeHtml}</div></div>
        <div class="detail-item full"><div class="detail-label">Описание</div><div class="detail-value detail-description" translate="no">${escapeHtml(item.description || 'Не указано')}</div></div>
      </div>`;
      $('#contract-attachment-upload').hidden = !canWrite();
      $('#contract-edit-button').hidden = !canWrite();
      $('#contract-delete-button').hidden = !canWrite();
      renderEntityAttachments('#contract-attachments-list', '#contract-attachments-count', state.contracts.attachments, attachmentId => DocumentApi.contractAttachmentUrl(id, attachmentId), 'data-contract-attachment-delete', 'Вложений пока нет.');
      $('#contract-details-dialog').showModal();
    } catch (error) { if (error.status !== 401) showToast(error.message, true); }
  }

  async function uploadContractAttachment() {
    if (!canWrite() || !state.contracts.current) return;
    const input = $('#contract-attachment-file');
    const file = input.files && input.files[0];
    const error = $('#contract-attachment-error');
    error.hidden = true;
    if (!file) { error.textContent = 'Выберите файл для загрузки.'; error.hidden = false; return; }
    if (!ALLOWED_ATTACHMENT_EXTENSIONS.some(extension => file.name.toLowerCase().endsWith(extension))) {
      error.textContent = 'Недопустимый тип файла.'; error.hidden = false; return;
    }
    if (!file.size) { error.textContent = 'Пустой файл загружать нельзя.'; error.hidden = false; return; }
    if (file.size > ATTACHMENT_MAX_BYTES) { error.textContent = 'Файл превышает лимит 10 МБ.'; error.hidden = false; return; }
    const button = $('#contract-attachment-upload-button');
    button.disabled = true; button.textContent = 'Загрузка…';
    try {
      await DocumentApi.uploadContractAttachment(state.contracts.current.id, file);
      input.value = '';
      showToast(`Файл «${file.name}» загружен.`);
      await showContractDetails(state.contracts.current.id);
    } catch (requestError) {
      if (requestError.status !== 401) { error.textContent = requestError.message; error.hidden = false; }
    } finally { button.disabled = false; button.textContent = 'Загрузить'; }
  }

  // ------------------------------------------------------------------
  // Согласование
  // ------------------------------------------------------------------

  async function loadApprovals() {
    if (!hasApi('approvals')) return;
    const ticket = beginRequest('approvals');
    const body = $('#approvals-body');
    body.innerHTML = '<tr><td colspan="8" class="loading-cell"><span class="spinner"></span> Загружаем маршруты…</td></tr>';
    try {
      const result = await DocumentApi.approvals({
        view: state.approvals.view, status: state.approvals.status,
        limit: state.approvals.pageSize, offset: state.approvals.page * state.approvals.pageSize
      });
      if (!isCurrentRequest(ticket)) return;
      state.approvals.items = result.items || [];
      state.approvals.total = result.total || 0;
      renderApprovals();
    } catch (error) {
      if (!isCurrentRequest(ticket) || error.status === 401) return;
      body.innerHTML = `<tr><td colspan="8" class="empty-cell"><strong>Не удалось загрузить маршруты</strong><span>${escapeHtml(error.message)}</span></td></tr>`;
    }
  }

  function renderApprovals() {
    const body = $('#approvals-body');
    $('#approvals-count').textContent = `${state.approvals.total} ${plural(state.approvals.total, 'маршрут', 'маршрута', 'маршрутов')}`;
    if (!state.approvals.items.length) {
      body.innerHTML = '<tr><td colspan="8" class="empty-cell"><strong>Маршрутов нет</strong><span>Отправьте документ на согласование из его карточки.</span></td></tr>';
      renderSimplePagination('approvals', state.approvals);
      return;
    }
    const statusLabels = { in_progress: 'В процессе', approved: 'Согласовано', rejected: 'Отклонено', returned: 'На доработке', cancelled: 'Отменено' };
    body.innerHTML = state.approvals.items.map(item => {
      const canCancel = item.status === 'in_progress' && (item.is_initiator || isAdmin());
      return `
      <tr>
        <td><span class="id-text">#${item.id}</span></td>
        <td><strong translate="no">${escapeHtml(item.document_title || '—')}</strong></td>
        <td><span translate="no">${escapeHtml(item.initiator || '—')}</span></td>
        <td>${item.mode === 'parallel' ? 'Параллельный' : 'Последовательный'}</td>
        <td>${item.current_step || 1} из ${item.total_steps || 0} · решено ${item.decided_steps || 0}</td>
        <td><span translate="no">${escapeHtml(item.active_approver || '—')}</span>${item.my_pending ? ' <span class="status-pill status-progress">Ваш ход</span>' : ''}</td>
        <td>${statusPill(statusLabels[item.status] || item.status)}</td>
        <td><div class="row-actions">
          <button type="button" class="row-action" data-approval-action="view" data-id="${item.id}" title="Открыть маршрут">⌕</button>
          ${canCancel ? `<button type="button" class="row-action delete" data-approval-action="cancel" data-id="${item.id}" title="Отменить маршрут">×</button>` : ''}
        </div></td>
      </tr>`;
    }).join('');
    renderSimplePagination('approvals', state.approvals);
  }

  function renderApprovalDetails(approval) {
    state.currentApproval = approval;
    const statusLabels = { in_progress: 'В процессе', approved: 'Согласовано', rejected: 'Отклонено', returned: 'На доработке', cancelled: 'Отменено' };
    const stepLabels = { waiting: 'Ожидает', active: 'Текущий этап', approved: 'Одобрено', rejected: 'Отклонено', returned: 'На доработке', skipped: 'Пропущено' };
    $('#approval-details-content').innerHTML = `<div class="detail-grid">
      <div class="detail-item"><div class="detail-label">Маршрут</div><div class="detail-value">#${approval.id}</div></div>
      <div class="detail-item"><div class="detail-label">Статус</div><div class="detail-value">${statusPill(statusLabels[approval.status] || approval.status)}</div></div>
      <div class="detail-item full"><div class="detail-label">Документ</div><div class="detail-value" translate="no">${escapeHtml(approval.document_title || '—')}</div></div>
      <div class="detail-item"><div class="detail-label">Инициатор</div><div class="detail-value" translate="no">${escapeHtml(approval.initiator || '—')}</div></div>
      <div class="detail-item"><div class="detail-label">Режим</div><div class="detail-value">${approval.mode === 'parallel' ? 'Параллельный' : 'Последовательный'}</div></div>
      <div class="detail-item full"><div class="detail-label">Комментарий инициатора</div><div class="detail-value" translate="no">${escapeHtml(approval.comment || '—')}</div></div>
    </div>`;
    $('#approval-details-steps').innerHTML = (approval.steps || []).map(step => `<div class="step-row ${escapeHtml(step.status)}"><span class="step-num">${step.step_order}</span><div><strong translate="no">${escapeHtml(step.approver_username)}</strong><br><small class="muted">${escapeHtml(stepLabels[step.status] || step.status)}${step.decided_at ? ` · ${escapeHtml(formatDateTime(step.decided_at))}` : ''}</small></div><span class="step-comment" translate="no">${escapeHtml(step.comment || '')}</span></div>`).join('');
    const myPending = approval.status === 'in_progress' && (approval.steps || []).some(step => step.status === 'active' && state.user && step.approver_id === state.user.id);
    $('#approval-details-decision').hidden = !myPending;
    $('#approval-details-error').hidden = true;
    if ($('#approval-details-comment')) $('#approval-details-comment').value = '';
    const canCancel = approval.status === 'in_progress' && (approval.is_initiator || isAdmin() || approval.initiator === state.user?.username);
    $('#approval-details-cancel').hidden = !canCancel;
  }

  async function showApprovalDetails(id) {
    if (!hasApi('approval')) return;
    const ticket = beginRequest('approvalDetails');
    try {
      const approval = await DocumentApi.approval(id);
      if (!isCurrentRequest(ticket)) return;
      renderApprovalDetails(approval);
      $('#approval-details-dialog').showModal();
    } catch (error) { if (error.status !== 401) showToast(error.message, true); }
  }

  async function decideApprovalDetails(decision) {
    if (!state.currentApproval) return;
    const comment = ($('#approval-details-comment')?.value || '').trim();
    const error = $('#approval-details-error');
    error.hidden = true;
    if ((decision === 'reject' || decision === 'return') && !comment) {
      error.textContent = 'Для отклонения или возврата на доработку нужен комментарий.';
      error.hidden = false;
      return;
    }
    try {
      const updated = await DocumentApi.decideApproval(state.currentApproval.id, { decision, comment });
      showToast(decision === 'approve' ? 'Документ одобрен.' : decision === 'reject' ? 'Документ отклонён.' : 'Документ возвращён на доработку.');
      renderApprovalDetails({ ...updated, is_initiator: updated.initiator === state.user?.username });
      loadApprovals();
      defer(() => { loadDashboard(); loadNotifications(); });
    } catch (requestError) {
      if (requestError.status !== 401) { error.textContent = requestError.message; error.hidden = false; }
    }
  }

  async function cancelApproval(id) {
    if (!window.confirm('Отменить маршрут согласования?')) return;
    try {
      await DocumentApi.cancelApproval(id);
      showToast('Маршрут отменён.');
      closeDialogs();
      loadApprovals();
      defer(() => { loadDashboard(); loadNotifications(); });
    } catch (error) { if (error.status !== 401) showToast(error.message, true); }
  }

  // ------------------------------------------------------------------
  // Архив
  // ------------------------------------------------------------------

  async function loadArchive() {
    if (!hasApi('list')) return;
    const ticket = beginRequest('archive');
    const body = $('#archive-body');
    body.innerHTML = '<tr><td colspan="7" class="loading-cell"><span class="spinner"></span> Загружаем архив…</td></tr>';
    try {
      const result = await DocumentApi.list({
        archived: true, search: state.archive.search, sort_by: 'updated_at', sort_dir: 'desc',
        limit: state.archive.pageSize, offset: state.archive.page * state.archive.pageSize
      });
      if (!isCurrentRequest(ticket)) return;
      state.archive.items = result.items || [];
      state.archive.total = result.total || 0;
      $('#archive-count').textContent = `${state.archive.total} ${plural(state.archive.total, 'запись', 'записи', 'записей')}`;
      if (!state.archive.items.length) {
        body.innerHTML = '<tr><td colspan="7" class="empty-cell"><strong>Архив пуст</strong><span>Перемещайте завершённые документы в архив из списка.</span></td></tr>';
      } else {
        body.innerHTML = state.archive.items.map(item => `
          <tr>
            <td><span class="id-text">#${item.id}</span></td>
            <td><div class="document-title"><span class="file-icon">▣</span><span><strong translate="no">${escapeHtml(item.title)}</strong><small translate="no">${escapeHtml(item.description || '')}</small></span></div></td>
            <td><span class="category-pill" translate="no">${escapeHtml(item.category)}</span></td>
            <td>${escapeHtml(formatDate(item.date))}</td>
            <td>${statusPill(item.status)}</td>
            <td>${escapeHtml(formatDateTime(item.archived_at))}<br><small class="muted" translate="no">${escapeHtml(item.archived_by || '')}</small></td>
            <td><div class="row-actions">
              <button type="button" class="row-action" data-archive-action="view" data-id="${item.id}" title="Просмотреть">⌕</button>
              ${canWrite() ? `<button type="button" class="row-action" data-archive-action="restore" data-id="${item.id}" title="Восстановить">↺</button><button type="button" class="row-action delete" data-archive-action="delete" data-id="${item.id}" title="Удалить навсегда">⌫</button>` : ''}
            </div></td>
          </tr>`).join('');
      }
      renderSimplePagination('archive', state.archive);
    } catch (error) {
      if (!isCurrentRequest(ticket) || error.status === 401) return;
      body.innerHTML = `<tr><td colspan="7" class="empty-cell"><strong>Не удалось загрузить архив</strong><span>${escapeHtml(error.message)}</span></td></tr>`;
    }
  }

  // ------------------------------------------------------------------
  // Организация
  // ------------------------------------------------------------------

  function scopedOrgBranches(org) {
    return (org?.branches && org.branches.length) ? org.branches : (org?.branches_all || []);
  }

  function scopedOrgDepartments(org) {
    if (org?.branches && org.branches.length) {
      return org.branches.flatMap(branch => branch.departments || []);
    }
    return org?.departments_all || [];
  }

  async function getOrg(force = false) {
    if (state.org && !force) return state.org;
    if (!hasApi('organization')) return { branches: [], branches_all: [], departments_all: [], employees: [], manageable_branch_ids: [], manageable_department_ids: [], can_manage_branches: false };
    const org = await DocumentApi.organization();
    state.org = org;
    state.meta.branches = scopedOrgBranches(org);
    state.meta.departments = scopedOrgDepartments(org);
    state.meta.employees = org.employees || [];
    state.meta.loaded = true;
    return org;
  }

  async function loadOrgCache() {
    try {
      const org = await getOrg(true);
      const canManageAny = Boolean(
        org.can_manage_branches
        || (org.manageable_branch_ids && org.manageable_branch_ids.length)
        || (org.manageable_department_ids && org.manageable_department_ids.length)
      );
      if ($('#add-branch')) $('#add-branch').hidden = !org.can_manage_branches;
      if ($('#org-assign-user')) $('#org-assign-user').hidden = !canManageAny;
    } catch (_) { /* необязательно */ }
  }

  async function ensureOrgAndMeta() {
    try {
      if (!state.org) await getOrg(true);
      if (!state.meta.loaded) await loadFiltersMeta();
      if ((!state.meta.branches || !state.meta.branches.length) && state.org) {
        state.meta.branches = scopedOrgBranches(state.org);
        state.meta.departments = scopedOrgDepartments(state.org);
      }
    } catch (_) { /* селекты останутся пустыми */ }
  }

  function canManageBranch(branchId) {
    const list = state.org?.manageable_branch_ids || [];
    return list.map(String).includes(String(branchId));
  }

  function canManageDepartment(branchId, departmentId) {
    if (canManageBranch(branchId)) return true;
    const list = state.org?.manageable_department_ids || [];
    return list.map(String).includes(String(departmentId));
  }

  async function loadOrg() {
    if (!hasApi('organization')) return;
    const ticket = beginRequest('org');
    const tree = $('#org-tree');
    tree.innerHTML = '<div class="attachments-empty"><span class="spinner"></span> Загрузка структуры…</div>';
    try {
      const org = await DocumentApi.organization();
      if (!isCurrentRequest(ticket)) return;
      state.org = org;
      state.meta.branches = scopedOrgBranches(org);
      state.meta.departments = scopedOrgDepartments(org);
      state.meta.employees = org.employees || [];
      const canManageAny = Boolean(
        org.can_manage_branches
        || (org.manageable_branch_ids && org.manageable_branch_ids.length)
        || (org.manageable_department_ids && org.manageable_department_ids.length)
      );
      $('#add-branch').hidden = !org.can_manage_branches;
      if ($('#org-assign-user')) $('#org-assign-user').hidden = !canManageAny;
      renderOrgTree(org);
    } catch (error) {
      if (!isCurrentRequest(ticket) || error.status === 401) return;
      tree.innerHTML = `<div class="attachments-empty error">${escapeHtml(error.message)}</div>`;
    }
  }

  function renderOrgTree(org) {
    const container = $('#org-tree');
    const branches = org.branches || [];
    if (!branches.length) {
      container.innerHTML = `<div class="attachments-empty">Филиалов пока нет.${org.can_manage_branches ? ' Нажмите «Новый филиал», чтобы добавить первый.' : ''}</div>`;
      return;
    }
    container.innerHTML = branches.map(branch => {
      const manageable = canManageBranch(branch.id);
      const departments = branch.departments || [];
      const employees = branch.employees || [];
      const branchLevel = employees.filter(employee => !employee.department_id);
      const departmentCards = departments.map(department => {
        const members = employees.filter(employee => employee.department_id === department.id);
        const deptEditable = canManageDepartment(branch.id, department.id);
        return `<div class="department-card">
          <div class="department-top">
            <div><strong translate="no">${escapeHtml(department.name)}</strong><small>Руководитель: ${department.head_username ? `<span translate="no">${escapeHtml(department.head_username)}</span>` : '<span>не назначен</span>'}</small></div>
            <div class="department-actions">
              ${deptEditable ? `<button type="button" class="row-action" data-org-action="edit-department" data-branch="${branch.id}" data-id="${department.id}" title="Редактировать подразделение">✎</button>` : ''}${manageable ? `<button type="button" class="row-action delete" data-org-action="delete-department" data-branch="${branch.id}" data-id="${department.id}" title="Удалить подразделение">⌫</button>` : ''}
            </div>
          </div>
          <div class="employee-chips">${members.length ? members.map(employee => `<span class="employee-chip" translate="no"><b>${escapeHtml(employee.display_name || employee.username)}</b>${employee.position ? ` · ${escapeHtml(employee.position)}` : ''}</span>`).join('') : '<span class="muted">Сотрудников нет</span>'}</div>
        </div>`;
      }).join('');
      return `<article class="branch-card">
        <div class="branch-head">
          <div class="branch-title">
            <span class="branch-icon">◫</span>
            <div><strong translate="no">${escapeHtml(branch.name)}</strong><small>${[branch.code, branch.city, branch.address].filter(Boolean).length ? `<span translate="no">${escapeHtml([branch.code, branch.city, branch.address].filter(Boolean).join(' · '))}</span>` : 'Без адреса'}</small></div>
          </div>
          <div class="branch-meta">
            <span class="info-pill">Руководитель: ${branch.head_username ? `<b translate="no">${escapeHtml(branch.head_username)}</b>` : '<b>не назначен</b>'}</span>
            <span class="info-pill">Подразделений: ${departments.length}</span>
            <span class="info-pill">Сотрудников: ${employees.length}</span>
            ${manageable ? `<button type="button" class="button button-quiet small-button" data-org-action="add-department" data-branch="${branch.id}"><span aria-hidden="true">＋</span> Подразделение</button><button type="button" class="row-action" data-org-action="edit-branch" data-id="${branch.id}" title="Редактировать филиал">✎</button>` : ''}
            ${org.can_manage_branches ? `<button type="button" class="row-action delete" data-org-action="delete-branch" data-id="${branch.id}" title="Удалить филиал">⌫</button>` : ''}
          </div>
        </div>
        <div class="departments-list">${departmentCards || '<div class="attachments-empty">Подразделений пока нет.</div>'}</div>
        ${branchLevel.length ? `<div class="branch-employees"><div class="employee-chips"><span class="muted">Без подразделения:</span>${branchLevel.map(employee => `<span class="employee-chip" translate="no"><b>${escapeHtml(employee.display_name || employee.username)}</b>${employee.position ? ` · ${escapeHtml(employee.position)}` : ''}</span>`).join('')}</div></div>` : ''}
      </article>`;
    }).join('');
  }

  function fillHeadSelect(selector, selectedId) {
    const employees = state.org?.employees || state.meta.employees || [];
    fillSelect(selector, employees.map(employee => ({ value: employee.id, label: `${employee.display_name || employee.username} (${employee.username})` })), 'Не назначен');
    if (selector && $(selector)) $(selector).value = selectedId ?? '';
  }

  async function openBranchForm(branch = null) {
    if (!state.org) await getOrg(true);
    $('#branch-form').reset();
    $('#branch-form-error').hidden = true;
    $('#branch-id').value = branch?.id ?? '';
    $('#branch-form-eyebrow').textContent = branch ? 'РЕДАКТИРОВАНИЕ ФИЛИАЛА' : 'НОВЫЙ ФИЛИАЛ';
    $('#branch-form-title').textContent = branch ? 'Редактировать филиал' : 'Добавить филиал';
    $('#branch-name').value = branch?.name ?? '';
    $('#branch-code').value = branch?.code ?? '';
    $('#branch-city').value = branch?.city ?? '';
    $('#branch-address').value = branch?.address ?? '';
    fillHeadSelect('#branch-head', branch?.head_user_id);
    $('#branch-head').disabled = !isAdmin();
    $('#branch-dialog').showModal();
  }

  async function openDepartmentForm(branchId, department = null) {
    if (!state.org) await getOrg(true);
    $('#department-form').reset();
    $('#department-form-error').hidden = true;
    $('#department-id').value = department?.id ?? '';
    $('#department-branch-id').value = branchId;
    const branch = (state.org?.branches_all || []).find(item => String(item.id) === String(branchId));
    $('#department-form-branch').textContent = branch ? `Филиал: ${branch.name}` : '—';
    $('#department-form-eyebrow').textContent = department ? 'РЕДАКТИРОВАНИЕ ПОДРАЗДЕЛЕНИЯ' : 'НОВОЕ ПОДРАЗДЕЛЕНИЕ';
    $('#department-form-title').textContent = department ? department.name : 'Добавить подразделение';
    $('#department-name').value = department?.name ?? '';
    fillHeadSelect('#department-head', department?.head_user_id);
    $('#department-dialog').showModal();
  }

  async function openAssignmentForm() {
    if (!state.org) await getOrg(true);
    $('#assignment-form').reset();
    $('#assignment-form-error').hidden = true;
    const employees = state.org?.employees || [];
    fillSelect('#assignment-user', employees.map(employee => ({ value: employee.id, label: `${employee.display_name || employee.username} (${employee.username})` })), 'Выберите сотрудника');
    fillSelect('#assignment-branch', (state.meta.branches || []).map(branch => ({ value: branch.id, label: branch.name })), 'Не указан');
    fillSelect('#assignment-department', (state.meta.departments || []).map(dept => ({ value: dept.id, label: dept.branch_name ? `${dept.branch_name} / ${dept.name}` : dept.name })), 'Не указано');
    $('#assignment-dialog').showModal();
  }

  // ------------------------------------------------------------------
  // Аналитика
  // ------------------------------------------------------------------

  function analyticsParams() {
    const params = state.analytics.params;
    return { date_from: params.date_from, date_to: params.date_to, branch_id: params.branch_id, department_id: params.department_id };
  }

  async function loadAnalyticsMeta() {
    await ensureOrgAndMeta();
    fillSelect('#analytics-branch', (state.meta.branches || []).map(branch => ({ value: branch.id, label: branch.name })), 'Все филиалы');
    fillSelect('#analytics-department', (state.meta.departments || []).map(dept => ({ value: dept.id, label: dept.branch_name ? `${dept.branch_name} / ${dept.name}` : dept.name })), 'Все подразделения');
    const params = state.analytics.params;
    if ($('#analytics-date-from')) $('#analytics-date-from').value = params.date_from || '';
    if ($('#analytics-date-to')) $('#analytics-date-to').value = params.date_to || '';
    if ($('#analytics-branch')) $('#analytics-branch').value = params.branch_id || '';
    if ($('#analytics-department')) $('#analytics-department').value = params.department_id || '';
  }

  function syncAnalyticsParamsFromInputs() {
    state.analytics.params = {
      date_from: $('#analytics-date-from')?.value || '',
      date_to: $('#analytics-date-to')?.value || '',
      branch_id: $('#analytics-branch')?.value || '',
      department_id: $('#analytics-department')?.value || ''
    };
  }

  function updateAnalyticsExportLinks() {
    if (!hasApi('analyticsExportUrl')) return;
    const xlsx = $('#analytics-export-xlsx');
    const pdf = $('#analytics-export-pdf');
    if (xlsx) xlsx.setAttribute('href', DocumentApi.analyticsExportUrl(analyticsParams(), 'xlsx'));
    if (pdf) pdf.setAttribute('href', DocumentApi.analyticsExportUrl(analyticsParams(), 'pdf'));
  }

  async function loadAnalytics() {
    if (!hasApi('analyticsOverview')) return;
    updateAnalyticsExportLinks();
    const ticket = beginRequest('analytics');
    try {
      const data = await DocumentApi.analyticsOverview(analyticsParams());
      if (!isCurrentRequest(ticket)) return;
      const docs = data.documents || {};
      const corr = data.correspondence || {};
      const contracts = data.contracts || {};
      const approvals = data.approvals || {};
      $('#analytics-total').textContent = docs.total ?? '—';
      $('#analytics-incoming').textContent = corr.incoming ?? '—';
      $('#analytics-outgoing').textContent = corr.outgoing ?? '—';
      $('#analytics-contracts').textContent = contracts.total ?? '—';
      $('#analytics-contracts-sub').textContent = `Истекает: ${contracts.expiring_soon ?? 0} · просрочено: ${contracts.expired ?? 0}`;
      $('#analytics-approved').textContent = approvals.approved ?? '—';
      $('#analytics-approvals-sub').textContent = `Отклонено: ${approvals.rejected ?? 0} · в процессе: ${approvals.in_progress ?? 0}`;
      $('#analytics-avg').textContent = approvals.avg_completion_hours ?? '—';
      $('#chart-monthly').innerHTML = renderMonthlyChart(data.monthly || []);
      $('#chart-branch').innerHTML = renderBarChart(docs.by_branch || [], { color: 'var(--blue)', title: 'Документы по филиалам' });
      $('#chart-department').innerHTML = renderBarChart(docs.by_department || [], { color: 'var(--violet)', title: 'Документы по подразделениям' });
      $('#chart-category').innerHTML = renderBarChart(docs.by_category || [], { color: 'var(--green)', title: 'Категории' });
      $('#chart-status').innerHTML = renderBarChart(docs.by_status || [], { color: 'var(--amber)', title: 'Статусы' });
      const approvalItems = [
        { label: 'Согласовано', count: approvals.approved || 0 },
        { label: 'Отклонено', count: approvals.rejected || 0 },
        { label: 'На доработке', count: approvals.returned || 0 },
        { label: 'В процессе', count: approvals.in_progress || 0 },
        { label: 'Отменено', count: approvals.cancelled || 0 }
      ];
      $('#chart-approvals').innerHTML = renderBarChart(approvalItems, { color: 'var(--green)', title: 'Согласование' });
      const activity = (data.user_activity || []).map(item => ({ label: item.username, count: item.actions }));
      $('#chart-activity').innerHTML = renderBarChart(activity, { color: 'var(--blue)', title: 'Активность пользователей' });
    } catch (error) {
      if (!isCurrentRequest(ticket) || error.status === 401) return;
      showToast(error.message, true);
    }
  }

  // ------------------------------------------------------------------
  // Настройки и уведомления
  // ------------------------------------------------------------------

  function loadSettings() {
    const user = state.user || {};
    const place = [user.branch_name, user.department_name].filter(Boolean).join(' / ');
    const placeHtml = place ? `<span translate="no">${escapeHtml(place)}</span>` : 'Не указано';
    $('#settings-profile').innerHTML = `<div class="detail-item"><div class="detail-label">Логин</div><div class="detail-value" translate="no">${escapeHtml(user.username || '—')}</div></div>
      <div class="detail-item"><div class="detail-label">Роль</div><div class="detail-value">${escapeHtml(roleLabel(user.role || '—'))}</div></div>
      <div class="detail-item"><div class="detail-label">ФИО</div><div class="detail-value" translate="no">${escapeHtml(user.full_name || '—')}</div></div>
      <div class="detail-item"><div class="detail-label">Должность</div><div class="detail-value" translate="no">${escapeHtml(user.position || '—')}</div></div>
      <div class="detail-item full"><div class="detail-label">Филиал / подразделение</div><div class="detail-value">${placeHtml}</div></div>`;
  }

  async function loadSettingsSystem() {
    try {
      const health = await DocumentApi.health();
      $('#settings-system').innerHTML = `<div class="detail-item"><div class="detail-label">Сервис</div><div class="detail-value">${escapeHtml(health.service || 'DocumentManager API')}</div></div>
        <div class="detail-item"><div class="detail-label">Версия</div><div class="detail-value">${escapeHtml(health.version || '—')}</div></div>
        <div class="detail-item"><div class="detail-label">Состояние</div><div class="detail-value">${health.status === 'ok' ? '<span class="status-pill status-done">Подключено</span>' : escapeHtml(health.status || '—')}</div></div>
        <div class="detail-item"><div class="detail-label">Адрес API</div><div class="detail-value">/api/v1</div></div>`;
    } catch (_) { /* информация о системе необязательна */ }
  }

  function renderNotifications(items) {
    const unread = items.filter(item => !item.is_read && !item.read_at).length;
    const badge = $('#notifications-badge');
    if (badge) { badge.hidden = unread <= 0; badge.textContent = unread; }
    const list = $('#notifications-list');
    if (!list) return;
    list.innerHTML = items.length ? items.map(item => `<button type="button" class="notification-item${(item.is_read || item.read_at) ? '' : ' unread'}" data-notification-id="${item.id}" data-notification-link="${escapeHtml(item.link || '')}"><strong>${escapeHtml(item.title)}</strong><span translate="no">${escapeHtml(item.message || '')}</span><time>${escapeHtml(formatDateTime(item.created_at))}</time></button>`).join('') : '<div class="attachments-empty">Новых уведомлений нет.</div>';
  }

  async function loadNotifications() {
    if (!hasApi('notifications')) return;
    const ticket = beginRequest('notifications');
    try {
      const result = await DocumentApi.notifications();
      if (!isCurrentRequest(ticket)) return;
      state.notifications = result.items || [];
      renderNotifications(state.notifications);
    } catch (_) { /* уведомления необязательны */ }
  }

  async function openNotification(link) {
    if (!link) return;
    const [kind, rawId] = String(link).split(':');
    const id = Number(rawId);
    if (!id) return;
    if (kind === 'approvals') { navigate('approvals'); showApprovalDetails(id); }
    else if (kind === 'correspondence') {
      try {
        const item = await DocumentApi.correspondenceItem(id);
        navigate(item?.kind === 'outgoing' ? 'outgoing' : 'incoming');
        showCorrespondenceDetails(id);
      } catch (_) {
        navigate('incoming');
        showCorrespondenceDetails(id);
      }
    }
    else if (kind === 'contracts') { navigate('contracts'); showContractDetails(id); }
  }

  // ------------------------------------------------------------------
  // Обработчики разделов
  // ------------------------------------------------------------------

  $('#add-document').addEventListener('click', () => openForm());
  $('#dashboard-new-document').addEventListener('click', () => openForm());
  $('#refresh-documents').addEventListener('click', () => { loadDocuments(); loadSummary(); });

  $('#document-form').addEventListener('submit', async event => {
    event.preventDefault();
    if (!canWrite()) return;
    const id = $('#document-id').value;
    const data = {
      title: $('#field-title').value.trim(), category: $('#field-category').value.trim(),
      date: $('#field-date').value, status: $('#field-status').value.trim(),
      description: $('#field-description').value.trim(),
      document_type: ($('#field-document-type')?.value || 'Общее'),
      branch_id: $('#field-branch')?.value ? Number($('#field-branch').value) : null,
      department_id: $('#field-department')?.value ? Number($('#field-department').value) : null
    };
    if (!data.title || !data.category || !data.date || !data.status) {
      $('#form-error').textContent = 'Заполните обязательные поля.';
      $('#form-error').hidden = false;
      return;
    }
    const save = $('#save-document');
    save.disabled = true;
    save.textContent = 'Сохранение…';
    try {
      if (id) await DocumentApi.update(Number(id), data);
      else await DocumentApi.create(data);
      $('#document-dialog').close();
      showToast(id ? 'Изменения сохранены.' : 'Документ добавлен.');
      state.page = 0;
      await Promise.all([loadDocuments(), loadSummary()]);
      defer(() => { loadDashboard(); loadFiltersMeta(); });
    } catch (error) {
      if (error.status === 401) return;
      $('#form-error').textContent = error.message;
      $('#form-error').hidden = false;
    } finally {
      save.disabled = false;
      save.textContent = id ? 'Сохранить изменения' : 'Сохранить документ';
    }
  });

  $('#documents-body').addEventListener('click', event => {
    const button = event.target.closest('button[data-action]');
    if (!button) return;
    const id = Number(button.dataset.id);
    if (button.dataset.action === 'view') showDetails(id);
    if (button.dataset.action === 'edit') {
      if (!canWrite()) return;
      const item = state.documents.find(document => document.id === id);
      if (item) openForm(item);
    }
    if (button.dataset.action === 'archive') archiveDocument(id);
    if (button.dataset.action === 'delete') deleteDocument(id);
  });
  $('#details-edit').addEventListener('click', () => {
    if (!state.currentDocument || !canWrite()) return;
    $('#details-dialog').close();
    openForm(state.currentDocument);
  });
  $('#details-archive').addEventListener('click', async () => {
    if (!state.currentDocument || !canWrite()) return;
    const id = state.currentDocument.id;
    const isArchived = $('#details-archive').dataset.archived === '1';
    $('#details-dialog').close();
    if (isArchived) {
      try {
        await DocumentApi.restore(id);
        showToast('Документ восстановлен из архива.');
        await Promise.all([loadArchive(), loadDocuments(), loadSummary()]);
        defer(loadDashboard);
      } catch (error) { if (error.status !== 401) showToast(error.message, true); }
    } else {
      await archiveDocument(id);
    }
  });
  $('#details-approve-start').addEventListener('click', openApprovalForm);
  $('#approval-approve').addEventListener('click', () => decideCurrentApproval('approve'));
  $('#approval-return').addEventListener('click', () => decideCurrentApproval('return'));
  $('#approval-reject').addEventListener('click', () => decideCurrentApproval('reject'));

  $('#approval-form').addEventListener('submit', async event => {
    event.preventDefault();
    const documentId = Number($('#approval-document-id').value);
    const approverIds = qsa($('#approval-approvers'), 'input[type=checkbox]:checked').map(input => Number(input.value));
    const error = $('#approval-form-error');
    error.hidden = true;
    if (!approverIds.length) {
      error.textContent = 'Выберите хотя бы одного согласующего.';
      error.hidden = false;
      return;
    }
    const button = $('#approval-submit');
    button.disabled = true;
    button.textContent = 'Запуск…';
    try {
      await DocumentApi.createApproval(documentId, { approver_ids: approverIds, mode: $('#approval-mode').value, comment: $('#approval-init-comment').value.trim() });
      $('#approval-dialog').close();
      showToast('Документ направлен на согласование.');
      if (state.currentDocument?.id === documentId) defer(() => loadDocumentApproval(documentId));
      loadDocuments(); loadSummary();
      defer(() => { loadDashboard(); loadNotifications(); });
    } catch (requestError) {
      if (requestError.status !== 401) { error.textContent = requestError.message; error.hidden = false; }
    } finally { button.disabled = false; button.textContent = 'Запустить согласование'; }
  });

  $('#attachment-upload-button').addEventListener('click', uploadAttachment);
  $('#attachments-list').addEventListener('click', async event => {
    const ocrButton = event.target.closest('button[data-attachment-ocr]');
    if (ocrButton) {
      const documentId = state.currentDocument?.id;
      ocrButton.disabled = true;
      try {
        await DocumentApi.recognizeAttachment(documentId, Number(ocrButton.dataset.attachmentOcr));
        await loadAttachments(documentId);
      } catch (error) {
        ocrButton.disabled = false;
        if (error.status !== 401) showToast(error.message, true);
      }
      return;
    }
    const button = event.target.closest('button[data-attachment-delete]');
    if (!button) return;
    deleteAttachment(Number(button.dataset.attachmentDelete));
  });

  // Пользователи
  $('#add-user').addEventListener('click', openUserForm);
  $('#user-form').addEventListener('submit', async event => {
    event.preventDefault();
    const username = $('#user-username').value.trim();
    const password = $('#user-password').value;
    const role = $('#user-role-select').value;
    const error = $('#user-form-error');
    if (!username || password.length < 8) {
      error.textContent = 'Укажите логин и пароль не короче 8 символов.';
      error.hidden = false;
      return;
    }
    const button = $('#save-user');
    button.disabled = true;
    button.textContent = 'Создание…';
    error.hidden = true;
    try {
      await DocumentApi.createUser({
        username, password, role,
        full_name: $('#user-full-name').value.trim(),
        position: $('#user-position').value.trim(),
        branch_id: $('#user-branch').value ? Number($('#user-branch').value) : null,
        department_id: $('#user-department').value ? Number($('#user-department').value) : null
      });
      $('#user-dialog').close();
      $('#user-password').value = '';
      showToast('Пользователь создан.');
      await loadUsers();
      defer(loadOrgCache);
    } catch (requestError) {
      error.textContent = requestError.message;
      error.hidden = false;
    } finally {
      button.disabled = false;
      button.textContent = 'Создать пользователя';
    }
  });
  $('#user-edit-form').addEventListener('submit', async event => {
    event.preventDefault();
    const id = Number($('#user-edit-id').value);
    const data = {
      full_name: $('#user-edit-full-name').value.trim(),
      position: $('#user-edit-position').value.trim(),
      branch_id: $('#user-edit-branch').value ? Number($('#user-edit-branch').value) : null,
      department_id: $('#user-edit-department').value ? Number($('#user-edit-department').value) : null
    };
    if (!$('#user-edit-role').disabled) data.role = $('#user-edit-role').value;
    const error = $('#user-edit-error');
    error.hidden = true;
    try {
      await DocumentApi.updateUser(id, data);
      $('#user-edit-dialog').close();
      showToast('Профиль пользователя сохранён.');
      await loadUsers();
      defer(loadOrgCache);
    } catch (requestError) {
      error.textContent = requestError.message;
      error.hidden = false;
    }
  });
  $('#users-body').addEventListener('change', async event => {
    const select = event.target.closest('select[data-role-select]');
    if (!select) return;
    select.disabled = true;
    try {
      await DocumentApi.setUserRole(Number(select.dataset.roleSelect), select.value);
      showToast('Роль изменена.');
    } catch (error) {
      showToast(error.message, true);
    }
    await loadUsers();
  });
  $('#users-body').addEventListener('click', async event => {
    const button = event.target.closest('button[data-user-action]');
    if (!button) return;
    const id = Number(button.dataset.id);
    if (button.dataset.userAction === 'edit') {
      const user = state.users.find(item => item.id === id);
      if (!state.meta.loaded) await ensureOrgAndMeta();
      openUserEdit(user);
    }
    if (button.dataset.userAction === 'revoke') {
      try {
        const result = await DocumentApi.revokeSessions(id);
        showToast(`Отозвано сессий: ${result.revoked}.`);
      } catch (error) { showToast(error.message, true); }
    }
    if (button.dataset.userAction === 'delete') {
      const username = button.closest('tr')?.querySelector('strong')?.textContent || `#${id}`;
      if (!window.confirm(`Удалить пользователя «${username}»? Все его сессии будут завершены.`)) return;
      try {
        await DocumentApi.deleteUser(id);
        showToast('Пользователь удалён.');
        await loadUsers();
        defer(loadOrgCache);
      } catch (error) { showToast(error.message, true); }
    }
  });

  // Фильтры документов
  $('#toggle-filters').addEventListener('click', () => { const box = $('#advanced-filters'); box.hidden = !box.hidden; });
  $('#reset-filters').addEventListener('click', resetDocumentFilters);
  $('#active-filters').addEventListener('click', event => {
    const remove = event.target.closest('button[data-remove-filter]');
    if (remove) { removeFilter(remove.dataset.removeFilter); return; }
    if (event.target.closest('#clear-all-filters')) resetDocumentFilters();
  });
  const bindDocumentFilter = (selector, key) => {
    const element = $(selector);
    if (!element) return;
    element.addEventListener('change', () => {
      if (key === 'category' || key === 'status') state[key] = element.value.trim();
      else state.filters[key] = element.value.trim();
      state.page = 0;
      loadDocuments();
    });
  };
  bindDocumentFilter('#category-filter', 'category');
  bindDocumentFilter('#status-filter', 'status');
  bindDocumentFilter('#filter-author', 'author');
  bindDocumentFilter('#filter-editor', 'editor');
  bindDocumentFilter('#filter-department', 'department_id');
  bindDocumentFilter('#filter-type', 'document_type');
  bindDocumentFilter('#filter-date-from', 'date_from');
  bindDocumentFilter('#filter-date-to', 'date_to');
  bindDocumentFilter('#filter-updated-from', 'updated_from');
  bindDocumentFilter('#filter-updated-to', 'updated_to');
  $('#filter-branch').addEventListener('change', event => {
    state.filters.branch_id = event.target.value.trim();
    const departments = departmentOptionsFor($('#filter-branch').value).map(dept => ({ value: dept.id, label: dept.branch_name && !$('#filter-branch').value ? `${dept.branch_name} / ${dept.name}` : dept.name }));
    fillSelect('#filter-department', departments, 'Все подразделения');
    state.filters.department_id = '';
    state.page = 0;
    loadDocuments();
  });
  $('#sort-by').addEventListener('change', event => { state.sortBy = event.target.value; state.page = 0; loadDocuments(); });
  $('#sort-dir').addEventListener('change', event => { state.sortDir = event.target.value; state.page = 0; loadDocuments(); });
  let searchTimer;
  $('#search-input').addEventListener('input', event => {
    window.clearTimeout(searchTimer);
    searchTimer = window.setTimeout(() => { state.search = event.target.value.trim(); state.page = 0; loadDocuments(); }, 250);
  });
  $('#prev-page').addEventListener('click', () => { if (state.page > 0) { state.page--; loadDocuments(); } });
  $('#next-page').addEventListener('click', () => { if ((state.page + 1) * state.pageSize < state.total) { state.page++; loadDocuments(); } });
  $('#page-size').addEventListener('change', event => { state.pageSize = Number(event.target.value); state.page = 0; loadDocuments(); });
  $('#global-search').addEventListener('keydown', event => {
    if (event.key !== 'Enter') return;
    event.preventDefault();
    state.search = event.target.value.trim();
    if ($('#search-input')) $('#search-input').value = state.search;
    state.page = 0;
    showView('documents');
    loadDocuments(); loadSummary();
    defer(loadDashboard);
  });
  $('#dashboard-refresh').addEventListener('click', () => { loadDashboard(); loadSummary(); loadNotifications(); });
  $('#dashboard-all-documents').addEventListener('click', () => navigate('documents'));
  $('#dashboard-documents').addEventListener('click', event => {
    const button = event.target.closest('button[data-dashboard-view]');
    if (button) showDetails(Number(button.dataset.dashboardView));
  });
  $('#documents-export-toggle').addEventListener('click', event => {
    event.stopPropagation();
    const menu = $('#documents-export-menu');
    menu.hidden = !menu.hidden;
  });
  $('#documents-export-menu').addEventListener('click', event => {
    const item = event.target.closest('button[data-export]');
    if (!item || !hasApi('analyticsExportUrl')) return;
    $('#documents-export-menu').hidden = true;
    window.location.href = DocumentApi.analyticsExportUrl({}, item.dataset.export);
  });

  // Быстрые действия
  qsa(document, '[data-quick]').forEach(button => {
    button.addEventListener('click', () => {
      const action = button.dataset.quick;
      if (action === 'new-doc') openForm();
      else if (action === 'new-incoming') { navigate('incoming'); openCorrespondenceForm(); }
      else if (action === 'new-outgoing') { state.corr.kind = 'outgoing'; navigate('outgoing'); openCorrespondenceForm(); }
      else if (action === 'new-contract') { navigate('contracts'); openContractForm(); }
      else if (action === 'approvals') navigate('approvals');
      else if (action === 'analytics') navigate('analytics');
    });
  });

  // Навигация
  const NAV_HANDLERS = [
    ['#nav-dashboard', 'dashboard'], ['#nav-documents', 'documents'],
    ['#nav-incoming', 'incoming'], ['#nav-outgoing', 'outgoing'],
    ['#nav-contracts', 'contracts'], ['#nav-approvals', 'approvals'],
    ['#nav-archive', 'archive'], ['#nav-org', 'org'], ['#nav-users', 'users'],
    ['#nav-analytics', 'analytics'], ['#nav-settings', 'settings']
  ];
  NAV_HANDLERS.forEach(([selector, view]) => {
    const element = $(selector);
    if (!element) return;
    element.addEventListener('click', event => {
      event.preventDefault();
      if (!state.user) return;
      if (view === 'users' && !isAdmin()) return;
      if (state.view === view && !(view === 'incoming' || view === 'outgoing')) {
        if (view === 'incoming' || view === 'outgoing') return;
      }
      navigate(view);
    });
  });
  function sidebarIsOpen() {
    const sidebar = $('#sidebar');
    return Boolean(sidebar && typeof sidebar.classList.contains === 'function' && sidebar.classList.contains('open'));
  }
  $('#sidebar-toggle').addEventListener('click', () => {
    setSidebarOpen(!sidebarIsOpen());
  });
  $('#sidebar-overlay').addEventListener('click', () => {
    setSidebarOpen(false);
  });
  $('#sidebar-close').addEventListener('click', () => {
    setSidebarOpen(false);
  });
  $('#mobile-more').addEventListener('click', () => {
    setSidebarOpen(!sidebarIsOpen());
  });
  qsa(document, '[data-mobile-nav]').forEach(item => {
    item.addEventListener('click', event => {
      event.preventDefault();
      if (!state.user) return;
      const target = String(item.dataset.mobileNav || '').split(/\s+/)[0];
      if (target) navigate(target);
    });
  });

  // Уведомления
  $('#notifications-button').addEventListener('click', event => {
    event.stopPropagation();
    const panel = $('#notifications-panel');
    panel.hidden = !panel.hidden;
    if (!panel.hidden) loadNotifications();
  });
  $('#notifications-read-all').addEventListener('click', async () => {
    try {
      await DocumentApi.readAllNotifications();
      await loadNotifications();
      showToast('Все уведомления прочитаны.');
    } catch (error) { if (error.status !== 401) showToast(error.message, true); }
  });
  $('#notifications-list').addEventListener('click', async event => {
    const item = event.target.closest('button[data-notification-id]');
    if (!item) return;
    const id = Number(item.dataset.notificationId);
    try { await DocumentApi.readNotification(id); } catch (_) { /* уже прочитано */ }
    $('#notifications-panel').hidden = true;
    openNotification(item.dataset.notificationLink);
    defer(loadNotifications);
  });
  document.addEventListener('click', event => {
    if (!event.target.closest || (!event.target.closest('.notifications-wrap') && !event.target.closest('.menu-wrap'))) closeOpenMenus();
  });

  // Корреспонденция
  $('#add-correspondence').addEventListener('click', () => openCorrespondenceForm());
  $('#corr-refresh').addEventListener('click', () => { loadCorrespondence(); defer(loadCorrespondenceFilters); });
  $('#corr-reset').addEventListener('click', () => {
    state.corr.search = state.corr.status = state.corr.assignee = state.corr.date_from = state.corr.date_to = '';
    state.corr.sortBy = 'created_at'; state.corr.sortDir = 'desc'; state.corr.page = 0;
    ['#corr-search', '#corr-status', '#corr-assignee', '#corr-date-from', '#corr-date-to'].forEach(selector => { if ($(selector)) $(selector).value = ''; });
    $('#corr-sort-by').value = 'created_at'; $('#corr-sort-dir').value = 'desc';
    loadCorrespondence();
  });
  let corrTimer;
  $('#corr-search').addEventListener('input', event => {
    window.clearTimeout(corrTimer);
    corrTimer = window.setTimeout(() => { state.corr.search = event.target.value.trim(); state.corr.page = 0; loadCorrespondence(); }, 250);
  });
  [['#corr-status', 'status'], ['#corr-assignee', 'assignee'], ['#corr-date-from', 'date_from'], ['#corr-date-to', 'date_to'], ['#corr-sort-by', 'sortBy'], ['#corr-sort-dir', 'sortDir']].forEach(([selector, key]) => {
    $(selector).addEventListener('change', event => { state.corr[key] = event.target.value; state.corr.page = 0; loadCorrespondence(); });
  });
  $('#corr-prev').addEventListener('click', () => { if (state.corr.page > 0) { state.corr.page--; loadCorrespondence(); } });
  $('#corr-next').addEventListener('click', () => { if ((state.corr.page + 1) * state.corr.pageSize < state.corr.total) { state.corr.page++; loadCorrespondence(); } });
  $('#corr-field-branch').addEventListener('change', () => refreshDepartmentSelect('#corr-field-branch', '#corr-field-department'));
  $('#correspondence-body').addEventListener('click', event => {
    const button = event.target.closest('button[data-corr-action]');
    if (!button) return;
    const id = Number(button.dataset.id);
    const action = button.dataset.corrAction;
    if (action === 'view') showCorrespondenceDetails(id);
    if (action === 'edit') { const item = state.corr.items.find(entry => entry.id === id); if (item && canWrite()) openCorrespondenceForm(item); }
    if (action === 'delete' && canWrite()) {
      const item = state.corr.items.find(entry => entry.id === id);
      if (!window.confirm(`Удалить письмо «${item?.reg_number || `#${id}`}»? Вложения также будут удалены.`)) return;
      DocumentApi.deleteCorrespondence(id).then(() => { showToast('Письмо удалено.'); loadCorrespondence(); }).catch(error => { if (error.status !== 401) showToast(error.message, true); });
    }
  });
  $('#correspondence-form').addEventListener('submit', async event => {
    event.preventDefault();
    const id = $('#corr-id').value;
    const kind = $('#corr-kind').value;
    const error = $('#corr-form-error');
    error.hidden = true;
    const subject = $('#corr-field-subject').value.trim();
    if (!subject) { error.textContent = 'Укажите тему письма.'; error.hidden = false; return; }
    const incoming = kind === 'incoming';
    const data = {
      subject,
      sender: $('#corr-field-sender').value.trim(),
      recipient: $('#corr-field-recipient').value.trim(),
      summary: $('#corr-field-summary').value.trim(),
      assignee: $('#corr-field-assignee').value,
      due_date: $('#corr-field-due-date').value || null,
      branch_id: $('#corr-field-branch').value ? Number($('#corr-field-branch').value) : null,
      department_id: $('#corr-field-department').value ? Number($('#corr-field-department').value) : null
    };
    if (incoming) data.received_date = $('#corr-field-received-date').value || null;
    else data.sent_date = $('#corr-field-sent-date').value || null;
    if (!id) {
      data.kind = kind;
      data.status = $('#corr-field-status').value;
    }
    const button = $('#save-correspondence');
    button.disabled = true;
    button.textContent = 'Сохранение…';
    const nextStatus = $('#corr-field-status').value;
    try {
      if (id) {
        await DocumentApi.updateCorrespondence(Number(id), data);
        if (nextStatus && nextStatus !== state.corr.editingStatus) {
          await DocumentApi.changeCorrespondenceStatus(Number(id), { status: nextStatus, comment: '' });
        }
      } else {
        await DocumentApi.createCorrespondence(data);
      }
      $('#correspondence-dialog').close();
      showToast(id ? 'Изменения сохранены.' : 'Письмо зарегистрировано.');
      if (incoming !== (state.corr.kind === 'incoming')) openCorrespondenceView(incoming ? 'incoming' : 'outgoing');
      else loadCorrespondence();
      defer(() => { loadDashboard(); loadNotifications(); });
    } catch (requestError) {
      if (requestError.status !== 401) { error.textContent = requestError.message; error.hidden = false; }
    } finally { button.disabled = false; button.textContent = 'Сохранить письмо'; }
  });
  $('#corr-status-form').addEventListener('submit', async event => {
    event.preventDefault();
    if (!state.corr.current) return;
    const error = $('#corr-status-error');
    error.hidden = true;
    try {
      await DocumentApi.changeCorrespondenceStatus(state.corr.current.id, {
        status: $('#corr-status-select').value, comment: $('#corr-status-comment').value.trim()
      });
      showToast('Статус письма изменён.');
      await showCorrespondenceDetails(state.corr.current.id);
      loadCorrespondence();
      defer(() => { loadDashboard(); loadNotifications(); });
    } catch (requestError) {
      if (requestError.status !== 401) { error.textContent = requestError.message; error.hidden = false; }
    }
  });
  $('#corr-edit-button').addEventListener('click', () => {
    if (!state.corr.current || !canWrite()) return;
    const item = state.corr.current;
    $('#correspondence-details-dialog').close();
    openCorrespondenceForm(item);
  });
  $('#corr-delete-button').addEventListener('click', async () => {
    if (!state.corr.current || !canWrite()) return;
    const item = state.corr.current;
    if (!window.confirm(`Удалить письмо «${item.reg_number}»? Вложения также будут удалены.`)) return;
    try {
      await DocumentApi.deleteCorrespondence(item.id);
      $('#correspondence-details-dialog').close();
      showToast('Письмо удалено.');
      loadCorrespondence();
      defer(loadDashboard);
    } catch (error) { if (error.status !== 401) showToast(error.message, true); }
  });
  $('#corr-attachment-upload-button').addEventListener('click', uploadCorrespondenceAttachment);
  $('#corr-attachments-list').addEventListener('click', async event => {
    const button = event.target.closest('button[data-corr-attachment-delete]');
    if (!button || !state.corr.current) return;
    if (!window.confirm('Удалить вложение?')) return;
    try {
      await DocumentApi.deleteCorrespondenceAttachment(state.corr.current.id, Number(button.dataset.corrAttachmentDelete));
      showToast('Вложение удалено.');
      await showCorrespondenceDetails(state.corr.current.id);
    } catch (error) { if (error.status !== 401) showToast(error.message, true); }
  });

  // Договоры
  $('#add-contract').addEventListener('click', () => openContractForm());
  $('#contracts-refresh').addEventListener('click', () => { loadContracts(); defer(loadContractFilters); });
  $('#contract-reset').addEventListener('click', () => {
    Object.assign(state.contracts, { search: '', status: '', counterparty: '', responsible: '', expiring: '', overdueOnly: false, sortBy: 'created_at', sortDir: 'desc', page: 0 });
    ['#contract-search', '#contract-status', '#contract-counterparty', '#contract-responsible', '#contract-expiring'].forEach(selector => { if ($(selector)) $(selector).value = ''; });
    if ($('#contract-overdue-only')) $('#contract-overdue-only').checked = false;
    $('#contract-sort-by').value = 'created_at'; $('#contract-sort-dir').value = 'desc';
    loadContracts();
  });
  let contractTimer;
  $('#contract-search').addEventListener('input', event => {
    window.clearTimeout(contractTimer);
    contractTimer = window.setTimeout(() => { state.contracts.search = event.target.value.trim(); state.contracts.page = 0; loadContracts(); }, 250);
  });
  [['#contract-status', 'status'], ['#contract-counterparty', 'counterparty'], ['#contract-responsible', 'responsible'], ['#contract-sort-by', 'sortBy'], ['#contract-sort-dir', 'sortDir']].forEach(([selector, key]) => {
    $(selector).addEventListener('change', event => { state.contracts[key] = event.target.value; state.contracts.page = 0; loadContracts(); });
  });
  $('#contract-expiring').addEventListener('change', event => { state.contracts.expiring = event.target.value; state.contracts.page = 0; loadContracts(); });
  $('#contract-overdue-only').addEventListener('change', event => { state.contracts.overdueOnly = event.target.checked; state.contracts.page = 0; loadContracts(); });
  $('#contracts-prev').addEventListener('click', () => { if (state.contracts.page > 0) { state.contracts.page--; loadContracts(); } });
  $('#contracts-next').addEventListener('click', () => { if ((state.contracts.page + 1) * state.contracts.pageSize < state.contracts.total) { state.contracts.page++; loadContracts(); } });
  $('#contract-field-branch').addEventListener('change', () => refreshDepartmentSelect('#contract-field-branch', '#contract-field-department'));
  $('#contracts-body').addEventListener('click', event => {
    const button = event.target.closest('button[data-contract-action]');
    if (!button) return;
    const id = Number(button.dataset.id);
    const action = button.dataset.contractAction;
    if (action === 'view') showContractDetails(id);
    if (action === 'edit') { const item = state.contracts.items.find(entry => entry.id === id); if (item && canWrite()) openContractForm(item); }
    if (action === 'delete' && canWrite()) {
      const item = state.contracts.items.find(entry => entry.id === id);
      if (!window.confirm(`Удалить договор «${item?.number || `#${id}`}»? Вложения также будут удалены.`)) return;
      DocumentApi.deleteContract(id).then(() => { showToast('Договор удалён.'); loadContracts(); }).catch(error => { if (error.status !== 401) showToast(error.message, true); });
    }
  });
  $('#contract-form').addEventListener('submit', async event => {
    event.preventDefault();
    const id = $('#contract-id').value;
    const error = $('#contract-form-error');
    error.hidden = true;
    const title = $('#contract-field-title').value.trim();
    const counterparty = $('#contract-field-counterparty').value.trim();
    if (!title || !counterparty) { error.textContent = 'Укажите название и контрагента.'; error.hidden = false; return; }
    const amountValue = $('#contract-field-amount').value;
    const data = {
      number: $('#contract-field-number').value.trim(),
      title, counterparty,
      signed_date: $('#contract-field-signed-date').value || null,
      end_date: $('#contract-field-end-date').value || null,
      amount: amountValue === '' ? null : Number(amountValue),
      currency: $('#contract-field-currency').value.trim() || 'KZT',
      responsible: $('#contract-field-responsible').value,
      status: $('#contract-field-status').value.trim() || 'Действует',
      description: $('#contract-field-description').value.trim(),
      branch_id: $('#contract-field-branch').value ? Number($('#contract-field-branch').value) : null,
      department_id: $('#contract-field-department').value ? Number($('#contract-field-department').value) : null
    };
    const button = $('#save-contract');
    button.disabled = true;
    button.textContent = 'Сохранение…';
    try {
      if (id) await DocumentApi.updateContract(Number(id), data);
      else await DocumentApi.createContract(data);
      $('#contract-dialog').close();
      showToast(id ? 'Изменения сохранены.' : 'Договор сохранён.');
      loadContracts();
      defer(() => { loadContractFilters(); loadDashboard(); });
    } catch (requestError) {
      if (requestError.status !== 401) { error.textContent = requestError.message; error.hidden = false; }
    } finally { button.disabled = false; button.textContent = 'Сохранить договор'; }
  });
  $('#contract-edit-button').addEventListener('click', () => {
    if (!state.contracts.current || !canWrite()) return;
    const item = state.contracts.current;
    $('#contract-details-dialog').close();
    openContractForm(item);
  });
  $('#contract-delete-button').addEventListener('click', async () => {
    if (!state.contracts.current || !canWrite()) return;
    const item = state.contracts.current;
    if (!window.confirm(`Удалить договор «${item.number}»? Вложения также будут удалены.`)) return;
    try {
      await DocumentApi.deleteContract(item.id);
      $('#contract-details-dialog').close();
      showToast('Договор удалён.');
      loadContracts();
      defer(loadDashboard);
    } catch (error) { if (error.status !== 401) showToast(error.message, true); }
  });
  $('#contract-attachment-upload-button').addEventListener('click', uploadContractAttachment);
  $('#contract-attachments-list').addEventListener('click', async event => {
    const button = event.target.closest('button[data-contract-attachment-delete]');
    if (!button || !state.contracts.current) return;
    if (!window.confirm('Удалить вложение?')) return;
    try {
      await DocumentApi.deleteContractAttachment(state.contracts.current.id, Number(button.dataset.contractAttachmentDelete));
      showToast('Вложение удалено.');
      await showContractDetails(state.contracts.current.id);
    } catch (error) { if (error.status !== 401) showToast(error.message, true); }
  });

  // Согласование
  $('#approvals-refresh').addEventListener('click', loadApprovals);
  $('#approval-view-filter').addEventListener('change', event => { state.approvals.view = event.target.value; state.approvals.page = 0; loadApprovals(); });
  $('#approval-status-filter').addEventListener('change', event => { state.approvals.status = event.target.value; state.approvals.page = 0; loadApprovals(); });
  $('#approvals-prev').addEventListener('click', () => { if (state.approvals.page > 0) { state.approvals.page--; loadApprovals(); } });
  $('#approvals-next').addEventListener('click', () => { if ((state.approvals.page + 1) * state.approvals.pageSize < state.approvals.total) { state.approvals.page++; loadApprovals(); } });
  $('#approvals-body').addEventListener('click', event => {
    const button = event.target.closest('button[data-approval-action]');
    if (!button) return;
    const id = Number(button.dataset.id);
    if (button.dataset.approvalAction === 'view') showApprovalDetails(id);
    if (button.dataset.approvalAction === 'cancel') cancelApproval(id);
  });
  $('#approval-details-approve').addEventListener('click', () => decideApprovalDetails('approve'));
  $('#approval-details-return').addEventListener('click', () => decideApprovalDetails('return'));
  $('#approval-details-reject').addEventListener('click', () => decideApprovalDetails('reject'));
  $('#approval-details-cancel').addEventListener('click', () => { if (state.currentApproval) cancelApproval(state.currentApproval.id); });

  // Архив
  $('#archive-refresh').addEventListener('click', loadArchive);
  let archiveTimer;
  $('#archive-search').addEventListener('input', event => {
    window.clearTimeout(archiveTimer);
    archiveTimer = window.setTimeout(() => { state.archive.search = event.target.value.trim(); state.archive.page = 0; loadArchive(); }, 250);
  });
  $('#archive-prev').addEventListener('click', () => { if (state.archive.page > 0) { state.archive.page--; loadArchive(); } });
  $('#archive-next').addEventListener('click', () => { if ((state.archive.page + 1) * state.archive.pageSize < state.archive.total) { state.archive.page++; loadArchive(); } });
  $('#archive-body').addEventListener('click', async event => {
    const button = event.target.closest('button[data-archive-action]');
    if (!button) return;
    const id = Number(button.dataset.id);
    const action = button.dataset.archiveAction;
    if (action === 'view') showDetails(id);
    if (action === 'restore' && canWrite()) {
      try {
        await DocumentApi.restore(id);
        showToast('Документ восстановлен из архива.');
        loadArchive(); loadSummary();
        defer(loadDashboard);
      } catch (error) { if (error.status !== 401) showToast(error.message, true); }
    }
    if (action === 'delete' && canWrite()) {
      if (!window.confirm('Удалить документ из архива безвозвратно? Это действие нельзя отменить.')) return;
      try {
        await DocumentApi.remove(id);
        showToast('Документ удалён.');
        loadArchive(); loadSummary();
        defer(loadDashboard);
      } catch (error) { if (error.status !== 401) showToast(error.message, true); }
    }
  });

  // Организация
  $('#org-refresh').addEventListener('click', loadOrg);
  $('#add-branch').addEventListener('click', () => { if (isAdmin()) openBranchForm(); });
  $('#org-assign-user').addEventListener('click', openAssignmentForm);
  $('#org-tree').addEventListener('click', async event => {
    const button = event.target.closest('button[data-org-action]');
    if (!button) return;
    const action = button.dataset.orgAction;
    const id = Number(button.dataset.id);
    const branchId = Number(button.dataset.branch);
    if (action === 'add-department') openDepartmentForm(branchId);
    if (action === 'edit-branch') {
      const branch = (state.org?.branches_all || []).find(item => item.id === id);
      openBranchForm(branch);
    }
    if (action === 'edit-department') {
      const department = (state.org?.departments_all || []).find(item => item.id === id);
      openDepartmentForm(department?.branch_id || branchId, department);
    }
    if (action === 'delete-branch' && isAdmin()) {
      if (!window.confirm('Удалить филиал? Удаление возможно только без связанных данных.')) return;
      try {
        await DocumentApi.deleteBranch(id);
        showToast('Филиал удалён.');
        await loadOrg();
        defer(loadFiltersMeta);
      } catch (error) { if (error.status !== 401) showToast(error.message, true); }
    }
    if (action === 'delete-department') {
      if (!window.confirm('Удалить подразделение? Удаление возможно только без связанных данных.')) return;
      try {
        await DocumentApi.deleteDepartment(id);
        showToast('Подразделение удалено.');
        await loadOrg();
        defer(loadFiltersMeta);
      } catch (error) { if (error.status !== 401) showToast(error.message, true); }
    }
  });
  $('#branch-form').addEventListener('submit', async event => {
    event.preventDefault();
    const id = $('#branch-id').value;
    const error = $('#branch-form-error');
    error.hidden = true;
    const data = {
      name: $('#branch-name').value.trim(), code: $('#branch-code').value.trim(),
      city: $('#branch-city').value.trim(), address: $('#branch-address').value.trim()
    };
    if (isAdmin() || !id) data.head_user_id = $('#branch-head').value ? Number($('#branch-head').value) : null;
    if (!data.name) { error.textContent = 'Укажите название филиала.'; error.hidden = false; return; }
    try {
      if (id) await DocumentApi.updateBranch(Number(id), data);
      else await DocumentApi.createBranch(data);
      $('#branch-dialog').close();
      showToast(id ? 'Филиал сохранён.' : 'Филиал создан.');
      await loadOrg();
      defer(loadFiltersMeta);
    } catch (requestError) {
      if (requestError.status !== 401) { error.textContent = requestError.message; error.hidden = false; }
    }
  });
  $('#department-form').addEventListener('submit', async event => {
    event.preventDefault();
    const id = $('#department-id').value;
    const branchId = Number($('#department-branch-id').value);
    const error = $('#department-form-error');
    error.hidden = true;
    const data = { name: $('#department-name').value.trim(), head_user_id: $('#department-head').value ? Number($('#department-head').value) : null };
    if (!data.name) { error.textContent = 'Укажите название подразделения.'; error.hidden = false; return; }
    try {
      if (id) await DocumentApi.updateDepartment(Number(id), data);
      else await DocumentApi.createDepartment(branchId, data);
      $('#department-dialog').close();
      showToast(id ? 'Подразделение сохранено.' : 'Подразделение создано.');
      await loadOrg();
      defer(loadFiltersMeta);
    } catch (requestError) {
      if (requestError.status !== 401) { error.textContent = requestError.message; error.hidden = false; }
    }
  });
  $('#assignment-user').addEventListener('change', event => {
    const employee = (state.org?.employees || []).find(item => String(item.id) === String(event.target.value));
    if (!employee) return;
    $('#assignment-branch').value = employee.branch_id ?? '';
    const options = departmentOptionsFor(employee.branch_id ?? '').map(dept => ({ value: dept.id, label: dept.branch_name && !employee.branch_id ? `${dept.branch_name} / ${dept.name}` : dept.name }));
    fillSelect('#assignment-department', options, 'Не указано');
    $('#assignment-department').value = employee.department_id ?? '';
    $('#assignment-position').value = employee.position || '';
  });
  $('#assignment-branch').addEventListener('change', () => {
    const options = departmentOptionsFor($('#assignment-branch').value).map(dept => ({ value: dept.id, label: dept.branch_name && !$('#assignment-branch').value ? `${dept.branch_name} / ${dept.name}` : dept.name }));
    fillSelect('#assignment-department', options, 'Не указано');
  });
  $('#assignment-form').addEventListener('submit', async event => {
    event.preventDefault();
    const userId = Number($('#assignment-user').value);
    const error = $('#assignment-form-error');
    error.hidden = true;
    if (!userId) { error.textContent = 'Выберите сотрудника.'; error.hidden = false; return; }
    try {
      let updated;
      const payload = {
        branch_id: $('#assignment-branch').value ? Number($('#assignment-branch').value) : null,
        department_id: $('#assignment-department').value ? Number($('#assignment-department').value) : null,
        position: $('#assignment-position').value.trim()
      };
      if (isAdmin() && hasApi('updateUser')) {
        try { updated = await DocumentApi.updateUser(userId, payload); }
        catch (_) { updated = await DocumentApi.assignOrgUser(userId, payload); }
      } else {
        updated = await DocumentApi.assignOrgUser(userId, payload);
      }
      $('#assignment-dialog').close();
      showToast('Сотрудник назначен.');
      await loadOrg();
      if (isAdmin() && state.view === 'users') defer(loadUsers);
      defer(loadFiltersMeta);
    } catch (requestError) {
      if (requestError.status !== 401) { error.textContent = requestError.message; error.hidden = false; }
    }
  });

  // Аналитика
  $('#analytics-refresh').addEventListener('click', loadAnalytics);
  $('#analytics-apply').addEventListener('click', () => {
    syncAnalyticsParamsFromInputs();
    loadAnalytics();
  });
  $('#analytics-reset').addEventListener('click', () => {
    state.analytics.params = { date_from: '', date_to: '', branch_id: '', department_id: '' };
    ['#analytics-date-from', '#analytics-date-to', '#analytics-branch', '#analytics-department'].forEach(selector => { if ($(selector)) $(selector).value = ''; });
    loadAnalyticsMeta();
    loadAnalytics();
  });
  $('#analytics-branch').addEventListener('change', () => {
    const options = departmentOptionsFor($('#analytics-branch').value).map(dept => ({ value: dept.id, label: dept.branch_name && !$('#analytics-branch').value ? `${dept.branch_name} / ${dept.name}` : dept.name }));
    fillSelect('#analytics-department', options, 'Все подразделения');
  });
  $('#analytics-export-xlsx').addEventListener('click', () => { syncAnalyticsParamsFromInputs(); updateAnalyticsExportLinks(); });
  $('#analytics-export-pdf').addEventListener('click', () => { syncAnalyticsParamsFromInputs(); updateAnalyticsExportLinks(); });

  // Настройки
  $('#password-form').addEventListener('submit', async event => {
    event.preventDefault();
    const error = $('#password-error');
    error.hidden = true;
    const currentPassword = $('#password-current').value;
    const newPassword = $('#password-new').value;
    if (!currentPassword || newPassword.length < 8) {
      error.textContent = 'Укажите текущий пароль и новый пароль не короче 8 символов.';
      error.hidden = false;
      return;
    }
    const button = $('#password-submit');
    button.disabled = true;
    button.textContent = 'Сохранение…';
    try {
      await DocumentApi.changePassword({ current_password: currentPassword, new_password: newPassword });
      $('#password-form').reset();
      showToast('Пароль изменён. Другие сессии завершены.');
    } catch (requestError) {
      if (requestError.status !== 401) { error.textContent = requestError.message; error.hidden = false; }
    } finally { button.disabled = false; button.textContent = 'Изменить пароль'; }
  });

  // Общие обработчики
  qsa(document, '[data-close]').forEach(button => button.addEventListener('click', () => {
    const dialog = $(`#${button.dataset.close}`);
    if (dialog) dialog.close();
  }));
  ['#field-branch', '#user-branch', '#user-edit-branch'].forEach(selector => {
    const element = $(selector);
    if (!element) return;
    element.addEventListener('change', () => {
      const targetSelector = { '#field-branch': '#field-department', '#user-branch': '#user-department', '#user-edit-branch': '#user-edit-department' }[selector];
      const options = departmentOptionsFor(element.value).map(dept => ({ value: dept.id, label: dept.branch_name && !element.value ? `${dept.branch_name} / ${dept.name}` : dept.name }));
      fillSelect(targetSelector, options, 'Не указано');
    });
  });
  document.addEventListener('keydown', event => {
    if (!state.user) return;
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
      event.preventDefault();
      const input = state.view === 'documents' ? $('#search-input') : $('#global-search');
      if (input) input.focus();
    }
    if (event.key === 'Escape') closeOpenMenus();
  });
  window.addEventListener('resize', () => {
    if (window.innerWidth > 960) setSidebarOpen(false);
  });

  // Мобильные карточки таблиц: подписи колонок для каждой ячейки.
  // Текст подписей хранится на русском, prefs.js переводит атрибут data-label.
  const TABLE_LABELS = {
    'documents-body': ['ID', 'НАЗВАНИЕ ДОКУМЕНТА', 'КАТЕГОРИЯ', 'ФИЛИАЛ / ПОДРАЗДЕЛЕНИЕ', 'ДАТА', 'СТАТУС', 'АВТОР', 'ДЕЙСТВИЯ'],
    'dashboard-documents': ['НАЗВАНИЕ', 'КАТЕГОРИЯ', 'ФИЛИАЛ', 'ДАТА', 'СТАТУС'],
    'correspondence-body': ['РЕГ. НОМЕР', 'ТЕМА', 'ОТПРАВИТЕЛЬ / ПОЛУЧАТЕЛЬ', 'ДАТА', 'ИСПОЛНИТЕЛЬ', 'СРОК', 'СТАТУС', 'ДЕЙСТВИЯ'],
    'contracts-body': ['НОМЕР', 'НАЗВАНИЕ', 'КОНТРАГЕНТ', 'ЗАКЛЮЧЁН', 'ОКОНЧАНИЕ', 'СУММА', 'ОТВЕТСТВЕННЫЙ', 'СТАТУС', 'ДЕЙСТВИЯ'],
    'approvals-body': ['ID', 'ДОКУМЕНТ', 'ИНИЦИАТОР', 'РЕЖИМ', 'ЭТАП', 'ТЕКУЩИЙ СОГЛАСУЮЩИЙ', 'СТАТУС', 'ДЕЙСТВИЯ'],
    'archive-body': ['ID', 'НАЗВАНИЕ', 'КАТЕГОРИЯ', 'ДАТА', 'СТАТУС', 'АРХИВИРОВАН', 'ДЕЙСТВИЯ'],
    'users-body': ['ID', 'ЛОГИН', 'СОТРУДНИК', 'ФИЛИАЛ / ПОДРАЗДЕЛЕНИЕ', 'РОЛЬ', 'ДЕЙСТВИЯ']
  };
  function decorateTables(root) {
    if (!root || typeof root.querySelector !== 'function') return;
    Object.keys(TABLE_LABELS).forEach(bodyId => {
      const body = root.querySelector(`#${bodyId}`);
      if (!body || typeof body.querySelectorAll !== 'function') return;
      const labels = TABLE_LABELS[bodyId];
      Array.from(body.querySelectorAll('tr')).forEach(row => {
        const cells = Array.from(row.children || []).filter(cell => cell.tagName === 'TD');
        if (cells.length !== labels.length) return;
        cells.forEach((cell, index) => {
          if (!cell.hasAttribute('data-label')) cell.setAttribute('data-label', labels[index]);
        });
      });
    });
  }
  if (typeof MutationObserver !== 'undefined' && document.body) {
    let decorateQueued = false;
    const scheduleDecorate = () => {
      if (decorateQueued) return;
      decorateQueued = true;
      const run = () => { decorateQueued = false; decorateTables(document); };
      if (typeof window.requestAnimationFrame === 'function') window.requestAnimationFrame(run);
      else setTimeout(run, 0);
    };
    new MutationObserver(scheduleDecorate).observe(document.body, { childList: true, subtree: true });
    decorateTables(document);
  }

  async function initialize() {
    $('#year').textContent = new Date().getFullYear();
    $('#app-shell').hidden = true;
    try {
      await DocumentApi.health();
      setConnection(true);
    } catch (error) {
      setConnection(false, 'Сервер недоступен');
      showLogin(`Сервер недоступен. Запустите backend командой python -m backend.main. (${error.message})`);
      return;
    }
    try {
      const user = await DocumentApi.me();
      enterApp(user, null);
    } catch (error) {
      if (error.status === 401) showLogin();
      else showLogin(error.message);
    }
  }
  initialize();
})();
