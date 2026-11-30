import { useState } from 'react';
import {
  Bell, BookOpen, BrainCircuit, ChevronDown, CircleHelp, Code2, FolderKanban, Github,
  LayoutDashboard, Menu, Settings, Users,
} from 'lucide-react';
import { Link, useNavigate } from 'react-router-dom';
import { useAuth } from '../context/AuthContext.jsx';

const navigation = [
  { label: 'Dashboard', Icon: LayoutDashboard, to: '/' },
  { label: 'Projects', Icon: FolderKanban, to: '/projects' },
  { label: 'GitHub', Icon: Github, to: '/integrations/github' },
  { label: 'AI Assistant', Icon: BrainCircuit },
  { label: 'Documentation', Icon: BookOpen },
];

export default function WorkspaceShell({ activeNav = 'Dashboard', breadcrumb, children }) {
  const { user, logout } = useAuth();
  const navigate = useNavigate();
  const [menuOpen, setMenuOpen] = useState(false);

  async function handleLogout() {
    await logout();
    navigate('/login', { replace: true });
  }

  const initials = user?.full_name?.split(/\s+/).map((part) => part[0]).join('').slice(0, 2).toUpperCase();

  return (
    <div className="app-shell">
      <aside className={`sidebar ${menuOpen ? 'sidebar-open' : ''}`}>
        <Link className="brand" to="/" aria-label="AI Functional Assistant home">
          <span className="brand-mark"><Code2 size={21} /></span>
          <span className="brand-name">function<span>al</span><small>APPLICATION ASSISTANT</small></span>
        </Link>
        <div className="workspace-label">WORKSPACE</div>
        <div className="workspace-switcher"><span className="workspace-avatar">{initials?.[0] || 'W'}</span><span className="workspace-copy"><strong>My Workspace</strong><small>Project workspace</small></span><ChevronDown size={15} /></div>
        <div className="nav-label">MENU</div>
        <nav aria-label="Main navigation">
          {navigation.map(({ label, Icon, to }) => to ? (
            <Link key={label} to={to} onClick={() => setMenuOpen(false)} className={`nav-link ${activeNav === label ? 'nav-link-active' : ''}`} aria-current={activeNav === label ? 'page' : undefined}>
              <Icon size={18} /><span>{label}</span>
            </Link>
          ) : (
            <a key={label} href="#" onClick={(event) => event.preventDefault()} className="nav-link"><Icon size={18} /><span>{label}</span></a>
          ))}
        </nav>
        <div className="nav-label team-label">TEAM</div>
        <nav aria-label="Team navigation">
          <a className="nav-link" href="#" onClick={(event) => event.preventDefault()}><Users size={18} /><span>User Management</span></a>
          <a className="nav-link" href="#" onClick={(event) => event.preventDefault()}><Settings size={18} /><span>Settings</span></a>
        </nav>
        <div className="sidebar-bottom">
          <div className="help-card"><span className="help-icon"><CircleHelp size={17} /></span><strong>Need a hand?</strong><p>Visit our help center for tips and guides.</p><a href="#" onClick={(event) => event.preventDefault()}>Open help center <span>↗</span></a></div>
          <div className="profile"><span className="profile-avatar">{initials}</span><span className="profile-copy"><strong>{user?.full_name}</strong><small>{user?.email}</small></span><button className="logout-button" type="button" onClick={handleLogout}>Sign out</button></div>
        </div>
      </aside>
      {menuOpen && <button className="mobile-scrim" aria-label="Close navigation" onClick={() => setMenuOpen(false)} />}
      <main className="main-area">
        <header className="topbar">
          <button className="mobile-menu" aria-label="Open navigation" onClick={() => setMenuOpen(true)}><Menu size={20} /></button>
          <div className="breadcrumbs"><span>Workspace</span><span className="crumb-divider">/</span><strong>{breadcrumb || activeNav}</strong></div>
          <div className="topbar-actions"><span className="environment-chip"><span /> Development</span><button className="icon-button notification" aria-label="Notifications"><Bell size={18} /><i /></button><span className="top-avatar">{initials?.[0]}</span></div>
        </header>
        {children}
      </main>
    </div>
  );
}
