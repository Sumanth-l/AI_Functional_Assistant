import { Navigate, Route, Routes } from 'react-router-dom';
import RequireAuth, { SessionRestoreFallback } from './components/RequireAuth.jsx';
import { AuthProvider, useAuth } from './context/AuthContext.jsx';
import Dashboard from './pages/Dashboard.jsx';
import Login from './pages/Login.jsx';
import Projects from './pages/Projects.jsx';
import CreateProject from './pages/CreateProject.jsx';
import ProjectDetails from './pages/ProjectDetails.jsx';
import GitHubIntegration from './pages/GitHubIntegration.jsx';
import RepositoryDetails from './pages/RepositoryDetails.jsx';
import Register from './pages/Register.jsx';

function GuestOnly({ children }) {
  const { user, loading, restoreError } = useAuth();
  if (loading) return <div className="auth-loading">Restoring your session…</div>;
  if (restoreError) return <SessionRestoreFallback />;
  return user ? <Navigate to="/" replace /> : children;
}

export default function App() {
  return (
    <AuthProvider>
      <Routes>
        <Route path="/login" element={<GuestOnly><Login /></GuestOnly>} />
        <Route path="/register" element={<GuestOnly><Register /></GuestOnly>} />
        <Route element={<RequireAuth />}>
          <Route path="/" element={<Dashboard />} />
          <Route path="/projects" element={<Projects />} />
          <Route path="/projects/new" element={<CreateProject />} />
          <Route path="/projects/:projectId" element={<ProjectDetails />} />
          <Route path="/integrations/github" element={<GitHubIntegration />} />
          <Route path="/integrations/github/repositories/:owner/:repo" element={<RepositoryDetails />} />
        </Route>
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </AuthProvider>
  );
}
