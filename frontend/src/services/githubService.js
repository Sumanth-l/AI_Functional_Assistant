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

export async function getGitHubBranches(owner, repository, page = 1, perPage = 100) {
  const { data } = await api.get(`/github/repositories/${encodeURIComponent(owner)}/${encodeURIComponent(repository)}/branches`, {
    params: { page, per_page: perPage },
  });
  return data;
}

export async function getConnectedRepositoryMetadata() {
  const { data } = await api.get('/github/repositories/metadata');
  return data;
}

export async function associateGitHubRepository(payload) {
  const { data } = await api.post('/github/repositories/associate', payload);
  return data;
}

export async function startRepositoryIngestion(repositoryId, branchName) {
  const { data } = await api.post(`/github/repositories/${repositoryId}/ingest`, { branch_name: branchName });
  return data;
}

export async function getRepositoryIngestionStatus(repositoryId) {
  const { data } = await api.get(`/github/repositories/${repositoryId}/ingestion-status`);
  return data.ingestion;
}

export async function getRepositoryFiles(repositoryId, page = 1, perPage = 100, search = '') {
  const { data } = await api.get(`/github/repositories/${repositoryId}/files`, {
    params: { page, per_page: perPage, ...(search ? { search } : {}) },
  });
  return data;
}

export async function getRepositoryFile(repositoryId, fileId) {
  const { data } = await api.get(`/github/repositories/${repositoryId}/files/${fileId}`);
  return data.file;
}
