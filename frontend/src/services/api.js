import axios from 'axios';
import { clearAccessToken, getAccessToken } from './tokenStorage.js';

const baseURL = (import.meta.env.VITE_API_BASE_URL || 'http://127.0.0.1:5000/api').replace(/\/$/, '');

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
    if (error.response?.status === 401 && getAccessToken()) {
      clearAccessToken();
      window.dispatchEvent(new Event('auth:unauthorized'));
    }
    if (!error.response) {
      error.userMessage = 'Unable to reach the API. Check that the Flask server is running.';
    } else {
      error.userMessage = error.response.data?.message || `The API returned an error (${error.response.status}).`;
    }
    return Promise.reject(error);
  },
);

export default api;
