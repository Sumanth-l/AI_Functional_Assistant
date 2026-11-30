import api from './api.js';

export async function getGitHubStatus() {
  const { data } = await api.get('/github/status');
  return data;
}

export async function beginGitHubConnection() {
  const { data } = await api.get('/github/connect');
  return data.authorization_url;
}

export async function disconnectGitHub() {
  const { data } = await api.delete('/github/disconnect');
  return data;
}

export async function getGitHubRepositories(page = 1, perPage = 30) {
  const { data } = await api.get('/github/repositories', { params: { page, per_page: perPage } });
  return data;
}

export async function getGitHubRepository(owner, repo) {
  const { data } = await api.get(`/github/repositories/${encodeURIComponent(owner)}/${encodeURIComponent(repo)}`);
  return data.repository;
}

export async function getGitHubBranches(owner, repo, page = 1, perPage = 100) {
  const { data } = await api.get(`/github/repositories/${encodeURIComponent(owner)}/${encodeURIComponent(repo)}/branches`, { params: { page, per_page: perPage } });
  return data;
}

export async function importGitHubRepository(payload) {
  const { data } = await api.post('/github/repositories/import', payload);
  return data.repository_import;
}
