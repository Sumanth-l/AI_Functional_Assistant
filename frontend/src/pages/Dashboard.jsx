import { useCallback, useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Activity, ArrowUpRight, Bell, BookOpen, Boxes, BrainCircuit, Check, ChevronDown,
  CircleHelp, Code2, FolderKanban, LayoutDashboard, Menu, RefreshCw, Settings,
  ShieldCheck, Users,
} from 'lucide-react';
import BackendStatus from '../components/BackendStatus.jsx';
import { useAuth } from '../context/AuthContext.jsx';
import { checkBackendHealth, getBackendInfo } from '../services/healthService.js';

const navigation = [
  { label: 'Dashboard', Icon: LayoutDashboard, active: true },
  { label: 'Projects', Icon: FolderKanban },
  { label: 'AI Assistant', Icon: BrainCircuit },
  { label: 'Documentation', Icon: BookOpen },
];

function formatTime(value) {
  if (!value) return 'Not checked yet';
  return new Intl.DateTimeFormat(undefined, { hour: 'numeric', minute: '2-digit', second: '2-digit' }).format(value);
}

function formatDate(value = new Date()) {
  return new Intl.DateTimeFormat(undefined, { weekday: 'long', month: 'long', day: 'numeric', year: 'numeric' }).format(value).toUpperCase();
}

export default function Dashboard() {
  const { user, logout } = useAuth();
  const navigate = useNavigate();
  const [status, setStatus] = useState('connecting');
  const [info, setInfo] = useState(null);
  const [error, setError] = useState('');
  const [lastChecked, setLastChecked] = useState(null);
  const [checking, setChecking] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);

  const handleLogout = async () => {
    await logout();
    navigate('/login', { replace: true });
  };

  const checkConnection = useCallback(async () => {
    setChecking(true);
    setStatus('connecting');
    setError('');
    try {
      const [health, backendInfo] = await Promise.all([checkBackendHealth(), getBackendInfo()]);
      if (health.status !== 'success') throw new Error(health.message || 'The health check did not succeed.');
      setInfo(backendInfo);
      setStatus('connected');
      setLastChecked(new Date());
    } catch (requestError) {
      setStatus('disconnected');
      setError(requestError.userMessage || requestError.message || 'The backend connection could not be verified.');
    } finally {
      setChecking(false);
    }
  }, []);

  useEffect(() => { checkConnection(); }, [checkConnection]);

  return (
    <div className="app-shell">
      <aside className={`sidebar ${menuOpen ? 'sidebar-open' : ''}`}>
        <a className="brand" href="/" aria-label="AI Functional Assistant home">
          <span className="brand-mark"><Code2 size={21} /></span>
          <span className="brand-name">function<span>al</span><small>APPLICATION ASSISTANT</small></span>
        </a>
        <div className="workspace-label">WORKSPACE</div>
        <button className="workspace-switcher" type="button">
          <span className="workspace-avatar">N</span>
          <span className="workspace-copy"><strong>My Workspace</strong><small>Project workspace</small></span>
          <ChevronDown size={15} />
        </button>
        <div className="nav-label">MENU</div>
        <nav aria-label="Main navigation">
          {navigation.map(({ label, Icon, active }) => (
            <a key={label} href={active ? '/' : '#'} onClick={(event) => { if (!active) event.preventDefault(); }}
              className={`nav-link ${active ? 'nav-link-active' : ''}`} aria-current={active ? 'page' : undefined}>
              <Icon size={18} /><span>{label}</span>
              {label === 'Projects' && <span className="nav-count">0</span>}
            </a>
          ))}
        </nav>
        <div className="nav-label team-label">TEAM</div>
        <nav aria-label="Team navigation">
          <a className="nav-link" href="#" onClick={(event) => event.preventDefault()}><Users size={18} /><span>User Management</span></a>
          <a className="nav-link" href="#" onClick={(event) => event.preventDefault()}><Settings size={18} /><span>Settings</span></a>
        </nav>
        <div className="sidebar-bottom">
          <div className="help-card"><span className="help-icon"><CircleHelp size={17} /></span><strong>Need a hand?</strong><p>Visit our help center for tips and guides.</p><a href="#" onClick={(event) => event.preventDefault()}>Open help center <span>↗</span></a></div>
          <div className="profile"><span className="profile-avatar">{user?.full_name?.split(/\s+/).map((part) => part[0]).join('').slice(0, 2).toUpperCase()}</span><span className="profile-copy"><strong>{user?.full_name}</strong><small>{user?.email}</small></span><button className="logout-button" type="button" onClick={handleLogout}>Sign out</button></div>
        </div>
      </aside>

      {menuOpen && <button className="mobile-scrim" aria-label="Close navigation" onClick={() => setMenuOpen(false)} />}

      <main className="main-area">
        <header className="topbar">
          <button className="mobile-menu" aria-label="Open navigation" onClick={() => setMenuOpen(true)}><Menu size={20} /></button>
          <div className="breadcrumbs"><span>Workspace</span><span className="crumb-divider">/</span><strong>Dashboard</strong></div>
          <div className="topbar-actions"><span className="environment-chip"><span /> Development</span><button className="icon-button notification" aria-label="Notifications"><Bell size={18} /><i /></button><span className="top-avatar">{user?.full_name?.[0]?.toUpperCase()}</span></div>
        </header>

        <div className="page-content">
          <section className="welcome-row">
            <div><div className="eyebrow">{formatDate()}</div><h1>Welcome back, {user?.full_name?.split(/\s+/)[0]} <span>✦</span></h1><p>Here’s what’s happening with your workspace today.</p></div>
            <button className="primary-button" onClick={checkConnection} disabled={checking}><RefreshCw size={16} className={checking ? 'spin' : ''} />{checking ? 'Checking…' : 'Test connection'}</button>
          </section>

          <section className="summary-grid" aria-label="Workspace summary">
            <article className="summary-card"><div className="summary-top"><span>Tracked projects</span><span className="summary-icon purple"><FolderKanban size={17} /></span></div><div className="summary-value">—</div><div className="summary-foot muted-foot">Connect a repository to get started</div></article>
            <article className="summary-card"><div className="summary-top"><span>Backend status</span><span className="summary-icon green"><Activity size={17} /></span></div><div className="status-value"><BackendStatus status={status} /></div><div className="summary-foot"><span className="live-dot" /> Live connection check</div></article>
            <article className="summary-card"><div className="summary-top"><span>API version</span><span className="summary-icon blue"><Boxes size={17} /></span></div><div className="summary-value version-value">{info?.api_version || '—'}</div><div className="summary-foot muted-foot">{info?.backend_framework || 'Waiting for backend response'}</div></article>
            <article className="summary-card"><div className="summary-top"><span>Service health</span><span className="summary-icon amber"><ShieldCheck size={17} /></span></div><div className="summary-value service-value">{info?.server_status || '—'}</div><div className="summary-foot muted-foot">Last checked {formatTime(lastChecked)}</div></article>
          </section>

          <section className="content-grid">
            <article className="panel connection-panel">
              <div className="panel-heading"><div><div className="panel-kicker">SYSTEM OVERVIEW</div><h2>Backend connection</h2></div><span className="connection-orb"><Activity size={18} /></span></div>
              <p className="panel-intro">Your dashboard connects directly to the application API to keep project insights up to date.</p>
              {error && <div className="error-banner" role="alert"><span>{error}</span><button onClick={checkConnection} disabled={checking}>Retry</button></div>}
              <div className="connection-details">
                <div className="detail-row"><span className="detail-label">Connection</span><BackendStatus status={status} /></div>
                <div className="detail-row"><span className="detail-label">Application</span><strong>{info?.application_name || 'AI Functional Application Assistant'}</strong></div>
                <div className="detail-row"><span className="detail-label">Framework</span><strong>{info?.backend_framework || '—'}</strong></div>
                <div className="detail-row"><span className="detail-label">API version</span><strong>{info?.api_version || '—'}</strong></div>
                <div className="detail-row"><span className="detail-label">Last successful check</span><strong>{formatTime(lastChecked)}</strong></div>
              </div>
              <div className="panel-footer"><span><span className={`signal ${status}`} /> Requests use your configured API endpoint</span><button className="text-button" onClick={checkConnection} disabled={checking}>Check again <ArrowUpRight size={14} /></button></div>
            </article>

            <article className="panel getting-started">
              <div className="panel-heading"><div><div className="panel-kicker">GETTING STARTED</div><h2>Your workspace, at a glance</h2></div><span className="sparkle">✳</span></div>
              <p className="panel-intro">Connect a code repository to start turning project activity into clear, useful answers.</p>
              <div className="steps-list">
                <div className="step-item"><span className="step-number done"><Check size={13} /></span><div><strong>Workspace created</strong><small>Your team space is ready to go.</small></div><span className="step-tag complete-tag">Complete</span></div>
                <div className="step-item"><span className="step-number">2</span><div><strong>Connect a repository</strong><small>Bring a project’s code and history into view.</small></div><span className="step-tag">Coming soon</span></div>
                <div className="step-item"><span className="step-number">3</span><div><strong>Explore project insights</strong><small>Ask questions about requirements and delivery.</small></div><span className="step-tag">Coming soon</span></div>
              </div>
              <div className="setup-note"><span>✦</span><p>We’re building a clearer way to understand the software behind your projects.</p></div>
            </article>
          </section>

          <section className="activity-panel panel"><div className="activity-title"><div><div className="panel-kicker">RECENT ACTIVITY</div><h2>Workspace activity</h2></div><button className="filter-button">All activity <ChevronDown size={14} /></button></div><div className="empty-state"><div className="empty-icon"><Activity size={21} /></div><strong>No activity yet</strong><p>When your workspace starts connecting to projects, updates will appear here.</p></div></section>
          <footer className="page-footer"><span>© 2026 AI Functional Assistant</span><span><span className="live-dot" /> API {status === 'connected' ? 'operational' : status === 'connecting' ? 'checking' : 'unavailable'}</span></footer>
        </div>
      </main>
    </div>
  );
}
