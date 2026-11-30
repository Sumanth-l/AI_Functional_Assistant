import { Navigate, Outlet } from 'react-router-dom';
import { useAuth } from '../context/AuthContext.jsx';

export default function RequireAuth() {
  const { user, loading, restoreError } = useAuth();
  if (loading) return <div className="auth-loading" role="status">Restoring your session…</div>;
  if (restoreError) return <SessionRestoreFallback />;
  return user ? <Outlet /> : <Navigate to="/login" replace />;
}

export function SessionRestoreFallback() {
  const { restoreError, retrySessionRestore } = useAuth();
  return <div className="auth-loading"><div className="session-recovery" role="alert"><p>{restoreError}</p><button className="primary-button" type="button" onClick={retrySessionRestore}>Retry session check</button></div></div>;
}
