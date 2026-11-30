import api from './api.js';

export async function checkBackendHealth() {
  const { data } = await api.get('/health');
  return data;
}

export async function getBackendInfo() {
  const { data } = await api.get('/info');
  return data;
}
