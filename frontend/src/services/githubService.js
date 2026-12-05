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

export async function startRepositoryAnalysis(repositoryId, force = false) {
  const { data } = await api.post(`/github/repositories/${repositoryId}/analyze`, force ? { force: true } : {});
  return data;
}

export async function getRepositoryAnalysisStatus(repositoryId, commitSha) {
  const { data } = await api.get(`/github/repositories/${repositoryId}/analysis-status`, {
    params: commitSha ? { commit_sha: commitSha } : {},
  });
  return data.analysis;
}

export async function getRepositoryAnalysis(repositoryId, commitSha) {
  const { data } = await api.get(`/github/repositories/${repositoryId}/analysis`, {
    params: commitSha ? { commit_sha: commitSha } : {},
  });
  return data.analysis;
}

export async function getRepositoryModules(repositoryId, commitSha) {
  const { data } = await api.get(`/github/repositories/${repositoryId}/modules`, {
    params: commitSha ? { commit_sha: commitSha } : {},
  });
  return data.modules;
}

export async function getRepositoryEntities(repositoryId, params = {}) {
  const { data } = await api.get(`/github/repositories/${repositoryId}/entities`, { params });
  return data;
}

export async function startRepositoryFunctionalAnalysis(repositoryId, force = false) {
  const { data } = await api.post(`/repositories/${repositoryId}/functional-analysis`, force ? { force: true } : {});
  return data;
}

export async function getRepositoryFunctionalAnalysis(repositoryId, commitSha) {
  const { data } = await api.get(`/repositories/${repositoryId}/functional-analysis`, {
    params: commitSha ? { commit_sha: commitSha } : {},
  });
  return data.analysis;
}

export async function getRepositoryFeatures(repositoryId, commitSha) {
  const { data } = await api.get(`/repositories/${repositoryId}/features`, { params: commitSha ? { commit_sha: commitSha } : {} });
  return data.features;
}

export async function getRepositoryBusinessRules(repositoryId, commitSha) {
  const { data } = await api.get(`/repositories/${repositoryId}/business-rules`, { params: commitSha ? { commit_sha: commitSha } : {} });
  return data.business_rules;
}

export async function getRepositoryWorkflows(repositoryId, commitSha) {
  const { data } = await api.get(`/repositories/${repositoryId}/workflows`, { params: commitSha ? { commit_sha: commitSha } : {} });
  return data.workflows;
}

export async function getRepositoryRoles(repositoryId, commitSha) {
  const { data } = await api.get(`/repositories/${repositoryId}/roles`, { params: commitSha ? { commit_sha: commitSha } : {} });
  return data;
}

export async function startRepositoryKnowledgeBuild(repositoryId, force = false) {
  const { data } = await api.post(`/repositories/${repositoryId}/knowledge-base/build`, force ? { force: true } : {});
  return data;
}

export async function getRepositoryKnowledgeStatus(repositoryId) {
  const { data } = await api.get(`/repositories/${repositoryId}/knowledge-base/status`);
  return data;
}

export async function getRepositoryKnowledgeStatistics(repositoryId) {
  const { data } = await api.get(`/repositories/${repositoryId}/knowledge-base/statistics`);
  return data.statistics;
}

export async function searchRepositoryKnowledge(repositoryId, question) {
  // Retrieval may call the local embedding model and Ollama chat generation.
  // The shared API client has a short timeout for ordinary CRUD endpoints.
  const { data } = await api.post(`/repositories/${repositoryId}/search`, { question }, { timeout: 300000 });
  return data;
}

export async function startRepositoryProcessing(repositoryId, retryFailed = false) {
  const { data } = await api.post(`/repositories/${repositoryId}/processing`, retryFailed ? { retry_failed: true } : {});
  return data.processing;
}

export async function getRepositoryProcessingStatus(repositoryId) {
  const { data } = await api.get(`/repositories/${repositoryId}/processing-status`);
  return data;
}

export async function stopRepositoryProcessing(repositoryId) {
  const { data } = await api.post(`/repositories/${repositoryId}/processing/cancel`);
  return data.processing;
}

export async function downloadRepositoryDocumentation(repositoryId) {
  const response = await api.get(`/repositories/${repositoryId}/documentation.pdf`, {
    responseType: 'blob',
    timeout: 120000,
    headers: { Accept: 'application/pdf' },
  });
  const disposition = response.headers['content-disposition'] || '';
  const filename = disposition.match(/filename="?([^";]+)"?/i)?.[1] || 'project-documentation.pdf';
  return { blob: response.data, filename };
}
