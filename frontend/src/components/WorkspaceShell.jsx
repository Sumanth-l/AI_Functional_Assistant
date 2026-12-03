import { useState } from 'react';
import { ChevronDown, Code2, Github, LogOut } from 'lucide-react';
import { Link, useNavigate } from 'react-router-dom';
import { useAuth } from '../context/AuthContext.jsx';

export default function WorkspaceShell({ githubConnection, children }) {
  const { user, logout } = useAuth();
  const navigate = useNavigate();
  const [profileOpen, setProfileOpen] = useState(false);
  const initials = user?.full_name?.split(/\s+/).map((part) => part[0]).join('').slice(0, 2).toUpperCase() || 'U';

  async function handleLogout() {
    await logout();
    navigate('/login', { replace: true });
  }

  return (
    <div className="app-shell workspace-shell">
      <header className="workspace-header">
        <Link className="workspace-brand" to="/" aria-label="AI Functional Assistant workspace">
          <span className="workspace-brand-mark"><Code2 size={19} /></span>
          <span>Functional<span className="workspace-brand-light"> Assistant</span></span>
        </Link>
        <div className="workspace-header-right">
          {githubConnection?.connected ? (
            <div className="workspace-github-account" title={`Connected as @${githubConnection.account?.login}`}>
              {githubConnection.account?.avatar_url ? <img src={githubConnection.account.avatar_url} alt="" /> : <Github size={16} />}
              <span><small>GITHUB</small><strong>@{githubConnection.account?.login}</strong></span>
              <span className="workspace-connected-dot" aria-label="Connected" />
            </div>
          ) : <span className="workspace-context"><Github size={15} /> Repository workspace</span>}
          <div className="workspace-profile-wrap">
            <button className="workspace-profile-button" type="button" aria-expanded={profileOpen} onClick={() => setProfileOpen((open) => !open)}>
              <span className="workspace-user-avatar">{initials}</span>
              <span className="workspace-user-copy"><strong>{user?.full_name || 'Account'}</strong><small>{user?.email}</small></span>
              <ChevronDown size={15} />
            </button>
            {profileOpen && <div className="workspace-profile-menu">
              <div><strong>{user?.full_name || 'Account'}</strong><small>{user?.email}</small></div>
              <button type="button" onClick={handleLogout}><LogOut size={15} /> Sign out</button>
            </div>}
          </div>
        </div>
      </header>
      <main className="workspace-main">{children}</main>
    </div>
  );
}
