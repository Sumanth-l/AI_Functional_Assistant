const TOKEN_KEY = 'ai-functional-assistant.access-token';

export function getAccessToken() {
  return window.sessionStorage.getItem(TOKEN_KEY);
}

export function saveAccessToken(token) {
  window.sessionStorage.setItem(TOKEN_KEY, token);
}

export function clearAccessToken() {
  window.sessionStorage.removeItem(TOKEN_KEY);
}
