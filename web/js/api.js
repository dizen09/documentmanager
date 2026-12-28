/* Единый HTTP-клиент Web-клиента. Использует тот же origin, что и FastAPI.
   Сессия хранится в HttpOnly-cookie — JavaScript не имеет к ней доступа. */
(() => {
  'use strict';

  class ApiError extends Error {
    constructor(message, status = null) {
      super(message);
      this.name = 'ApiError';
      this.status = status;
    }
  }

  // Поколение авторизации: растёт при успешном входе и при выходе.
  // Запрос запоминает поколение на старте; устаревший 401 не должен
  // завершать уже начатую новую сессию (в том числе после смены пользователя).
  let authGeneration = 0;

  function query(params = {}) {
    const search = new URLSearchParams();
    Object.entries(params).forEach(([key, value]) => {
      if (value === undefined || value === null) return;
      if (typeof value === 'boolean') {
        if (value) search.set(key, 'true');
        return;
      }
      if (String(value).trim() === '') return;
      search.set(key, String(value));
    });
    const text = search.toString();
    return text ? `?${text}` : '';
  }

  async function request(path, options = {}) {
    const requestGeneration = authGeneration;
    const isLogin = path.endsWith('/auth/login');
    const isLogout = path.endsWith('/auth/logout');
    if (isLogout) authGeneration += 1;
    let response;
    try {
      response = await fetch(path, {
        ...options,
        credentials: 'same-origin',
        headers: { 'Accept': 'application/json', ...(options.body ? { 'Content-Type': 'application/json' } : {}), ...options.headers }
      });
    } catch (error) {
      throw new ApiError('Не удалось связаться с сервером. Проверьте, запущен ли FastAPI.');
    }

    if (response.status === 401 && !isLogin && !isLogout && requestGeneration === authGeneration) {
      window.dispatchEvent(new CustomEvent('dm:unauthorized', {
        detail: { generation: requestGeneration }
      }));
    }

    if (!response.ok) {
      let detail = `Ошибка сервера (${response.status})`;
      try {
        const payload = await response.json();
        if (Array.isArray(payload.detail)) {
          detail = payload.detail.map(item => item.msg || String(item)).join('; ');
        } else if (payload.detail) {
          detail = String(payload.detail);
        }
      } catch (_) { /* Ответ мог быть не в JSON. */ }
      throw new ApiError(detail, response.status);
    }
    if (response.status === 204) {
      if (isLogin) authGeneration += 1;
      return null;
    }
    const payload = await response.json();
    if (isLogin) authGeneration += 1;
    return payload;
  }

  function uploadEntity(base, id, file) {
    return request(`${base}/${id}/attachments?filename=${encodeURIComponent(file.name)}`, {
      method: 'POST',
      body: file,
      headers: { 'Content-Type': 'application/octet-stream' }
    });
  }

  window.DocumentApi = Object.freeze({
    health: () => request('/health'),
    authGeneration: () => authGeneration,

    me: () => request('/api/v1/auth/me'),
    login: (username, password) => request('/api/v1/auth/login', {
      method: 'POST', body: JSON.stringify({ username, password })
    }),
    logout: () => request('/api/v1/auth/logout', { method: 'POST' }),
    changePassword: data => request('/api/v1/auth/change-password', {
      method: 'POST', body: JSON.stringify(data)
    }),

    listUsers: () => request('/api/v1/users'),
    createUser: data => request('/api/v1/users', {
      method: 'POST', body: JSON.stringify(data)
    }),
    updateUser: (id, data) => request(`/api/v1/users/${id}`, {
      method: 'PATCH', body: JSON.stringify(data)
    }),
    setUserRole: (id, role) => request(`/api/v1/users/${id}/role`, {
      method: 'PATCH', body: JSON.stringify({ role })
    }),
    deleteUser: id => request(`/api/v1/users/${id}`, { method: 'DELETE' }),
    revokeSessions: id => request(`/api/v1/users/${id}/sessions`, { method: 'DELETE' }),

    stats: () => request('/api/v1/documents/stats'),
    list: (params = {}) => request(`/api/v1/documents${query(params)}`),
    get: id => request(`/api/v1/documents/${id}`),
    create: data => request('/api/v1/documents', { method: 'POST', body: JSON.stringify(data) }),
    update: (id, data) => request(`/api/v1/documents/${id}`, { method: 'PUT', body: JSON.stringify(data) }),
    remove: id => request(`/api/v1/documents/${id}`, { method: 'DELETE' }),
    archive: id => request(`/api/v1/documents/${id}/archive`, { method: 'POST' }),
    restore: id => request(`/api/v1/documents/${id}/restore`, { method: 'POST' }),
    history: id => request(`/api/v1/documents/${id}/history`),
    documentFilters: () => request('/api/v1/documents/filters'),

    listAttachments: id => request(`/api/v1/documents/${id}/attachments`),
    uploadAttachment: (id, file) => request(`/api/v1/documents/${id}/attachments?filename=${encodeURIComponent(file.name)}`, {
      method: 'POST',
      body: file,
      headers: { 'Content-Type': 'application/octet-stream' }
    }),
    deleteAttachment: (documentId, attachmentId) => request(`/api/v1/documents/${documentId}/attachments/${attachmentId}`, { method: 'DELETE' }),
    recognizeAttachment: (documentId, attachmentId) => request(`/api/v1/documents/${documentId}/attachments/${attachmentId}/ocr`, { method: 'POST' }),
    attachmentDownloadUrl: (documentId, attachmentId) => `/api/v1/documents/${documentId}/attachments/${attachmentId}/download`,

    dashboard: () => request('/api/v1/dashboard'),
    documentApprovals: id => request(`/api/v1/documents/${id}/approvals`),
    createApproval: (documentId, data) => request(`/api/v1/documents/${documentId}/approvals`, {
      method: 'POST', body: JSON.stringify(data)
    }),
    approvals: (params = {}) => request(`/api/v1/approvals${query(params)}`),
    approval: id => request(`/api/v1/approvals/${id}`),
    decideApproval: (id, data) => request(`/api/v1/approvals/${id}/decision`, {
      method: 'POST', body: JSON.stringify(data)
    }),
    cancelApproval: id => request(`/api/v1/approvals/${id}/cancel`, { method: 'POST' }),

    correspondence: (params = {}) => request(`/api/v1/correspondence${query(params)}`),
    correspondenceFilters: params => request(`/api/v1/correspondence/filters${query(params || {})}`),
    correspondenceItem: id => request(`/api/v1/correspondence/${id}`),
    createCorrespondence: data => request('/api/v1/correspondence', { method: 'POST', body: JSON.stringify(data) }),
    updateCorrespondence: (id, data) => request(`/api/v1/correspondence/${id}`, { method: 'PUT', body: JSON.stringify(data) }),
    changeCorrespondenceStatus: (id, data) => request(`/api/v1/correspondence/${id}/status`, { method: 'POST', body: JSON.stringify(data) }),
    deleteCorrespondence: id => request(`/api/v1/correspondence/${id}`, { method: 'DELETE' }),
    correspondenceAttachments: id => request(`/api/v1/correspondence/${id}/attachments`),
    uploadCorrespondenceAttachment: (id, file) => uploadEntity('/api/v1/correspondence', id, file),
    deleteCorrespondenceAttachment: (id, attachmentId) => request(`/api/v1/correspondence/${id}/attachments/${attachmentId}`, { method: 'DELETE' }),
    correspondenceAttachmentUrl: (id, attachmentId) => `/api/v1/correspondence/${id}/attachments/${attachmentId}/download`,

    contracts: (params = {}) => request(`/api/v1/contracts${query(params)}`),
    contractFilters: () => request('/api/v1/contracts/filters'),
    contractItem: id => request(`/api/v1/contracts/${id}`),
    createContract: data => request('/api/v1/contracts', { method: 'POST', body: JSON.stringify(data) }),
    updateContract: (id, data) => request(`/api/v1/contracts/${id}`, { method: 'PUT', body: JSON.stringify(data) }),
    deleteContract: id => request(`/api/v1/contracts/${id}`, { method: 'DELETE' }),
    contractAttachments: id => request(`/api/v1/contracts/${id}/attachments`),
    uploadContractAttachment: (id, file) => uploadEntity('/api/v1/contracts', id, file),
    deleteContractAttachment: (id, attachmentId) => request(`/api/v1/contracts/${id}/attachments/${attachmentId}`, { method: 'DELETE' }),
    contractAttachmentUrl: (id, attachmentId) => `/api/v1/contracts/${id}/attachments/${attachmentId}/download`,

    organization: () => request('/api/v1/organization'),
    createBranch: data => request('/api/v1/organization/branches', { method: 'POST', body: JSON.stringify(data) }),
    updateBranch: (id, data) => request(`/api/v1/organization/branches/${id}`, { method: 'PUT', body: JSON.stringify(data) }),
    deleteBranch: id => request(`/api/v1/organization/branches/${id}`, { method: 'DELETE' }),
    createDepartment: (branchId, data) => request(`/api/v1/organization/departments?branch_id=${encodeURIComponent(branchId)}`, { method: 'POST', body: JSON.stringify(data) }),
    updateDepartment: (id, data) => request(`/api/v1/organization/departments/${id}`, { method: 'PUT', body: JSON.stringify(data) }),
    deleteDepartment: id => request(`/api/v1/organization/departments/${id}`, { method: 'DELETE' }),
    employees: (params = {}) => request(`/api/v1/organization/employees${query(params)}`),
    assignOrgUser: (id, data) => request(`/api/v1/organization/users/${id}`, { method: 'PATCH', body: JSON.stringify(data) }),

    notifications: () => request('/api/v1/notifications'),
    readNotification: id => request(`/api/v1/notifications/${id}/read`, { method: 'POST' }),
    readAllNotifications: () => request('/api/v1/notifications/read-all', { method: 'POST' }),

    analyticsOverview: (params = {}) => request(`/api/v1/analytics/overview${query(params)}`),
    analyticsExportUrl: (params = {}, format = 'xlsx') => `/api/v1/analytics/export${query({ ...params, format })}`
  });
})();
