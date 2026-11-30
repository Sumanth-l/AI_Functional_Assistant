import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react';
import { getCurrentUser, loginUser, logoutUser } from '../services/authService.js';
import { clearAccessToken, getAccessToken, saveAccessToken } from '../services/tokenStorage.js';
import { isAuthenticationFailure } from '../services/api.js';

const AuthContext = createContext(null);

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null);
  const [loading, setLoading] = useState(true);
  const [restoreError, setRestoreError] = useState('');
  const [restoreAttempt, setRestoreAttempt] = useState(0);

  const clearSession = useCallback(() => {
    clearAccessToken();
    setUser(null);
    setRestoreError('');
  }, []);

  useEffect(() => {
    let active = true;
    const restoreSession = async () => {
      if (!getAccessToken()) {
        if (active) {
          setUser(null);
          setRestoreError('');
          setLoading(false);
        }
        return;
      }
      try {
        const profile = await getCurrentUser();
        if (active) {
          setUser(profile);
          setRestoreError('');
        }
      } catch (error) {
        if (!active) return;
        if (isAuthenticationFailure(error)) clearSession();
        else setRestoreError('Your saved session could not be checked because the API is temporarily unavailable. Retry to continue without signing in again.');
      } finally {
        if (active) setLoading(false);
      }
    };
    const handleUnauthorized = () => clearSession();
    window.addEventListener('auth:unauthorized', handleUnauthorized);
    restoreSession();
    return () => {
      active = false;
      window.removeEventListener('auth:unauthorized', handleUnauthorized);
    };
  }, [clearSession, restoreAttempt]);

  const retrySessionRestore = useCallback(() => setRestoreAttempt((attempt) => attempt + 1), []);

  const login = useCallback(async (credentials) => {
    const result = await loginUser(credentials);
    saveAccessToken(result.access_token);
    setUser(result.user);
    return result.user;
  }, []);

  const logout = useCallback(async () => {
    try {
      if (getAccessToken()) await logoutUser();
    } catch {
      // Always clear local state, even if the server cannot be reached.
    } finally {
      clearSession();
    }
  }, [clearSession]);

  const value = useMemo(() => ({ user, loading, restoreError, retrySessionRestore, login, logout }), [user, loading, restoreError, retrySessionRestore, login, logout]);
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  const context = useContext(AuthContext);
  if (!context) throw new Error('useAuth must be used within an AuthProvider.');
  return context;
}
