import { Navigate, Outlet } from 'react-router-dom';
import { useAuth } from '../context/AuthContext.jsx';

export default function RequireAuth() {
  const { user, loading } = useAuth();
  if (loading) return <div className="auth-loading" role="status">Restoring your session…</div>;
  return user ? <Outlet /> : <Navigate to="/login" replace />;
}
