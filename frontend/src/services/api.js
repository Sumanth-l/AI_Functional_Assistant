import axios from 'axios';
import { clearAccessToken, getAccessToken } from './tokenStorage.js';

const baseURL = (import.meta.env.VITE_API_BASE_URL || 'http://127.0.0.1:5000/api').replace(/\/$/, '');
const AUTH_FAILURE_CODES = new Set([
  'auth_required',
  'invalid_access_token',
  'access_token_expired',
  'access_token_revoked',
  'account_unavailable',
]);
const LEGACY_AUTH_FAILURE_MESSAGES = new Set([
  'The access token is invalid.',
  'The access token has expired.',
  'The access token has been revoked.',
  'The access token could not be verified.',
  'The authenticated user is no longer available.',
]);

export function isAuthenticationFailure(error) {
  if (error.response?.status !== 401) return false;
  const data = error.response.data;
  return AUTH_FAILURE_CODES.has(data?.code) || LEGACY_AUTH_FAILURE_MESSAGES.has(data?.message);
}

const api = axios.create({
  baseURL,
  timeout: 8000,
  headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
});

api.interceptors.request.use((config) => {
  const token = getAccessToken();
  if (token) config.headers.Authorization = `Bearer ${token}`;
  return config;
});

api.interceptors.response.use(
  (response) => response,
  (error) => {
    if (isAuthenticationFailure(error) && getAccessToken()) {
      clearAccessToken();
      window.dispatchEvent(new Event('auth:unauthorized'));
    }
    if (error.code === 'ECONNABORTED' && /\/repositories\/\d+\/search(?:\?|$)/.test(error.config?.url || '')) {
      error.userMessage = 'Repository search timed out. Check that Ollama is responding, then retry.';
    } else if (!error.response) {
      error.userMessage = 'Unable to reach the API. Check that the Flask server is running.';
    } else {
      error.userMessage = error.response.data?.message || `The API returned an error (${error.response.status}).`;
    }
    return Promise.reject(error);
  },
);

export default api;
