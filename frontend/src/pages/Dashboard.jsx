import { useCallback, useEffect, useState } from 'react';
import {
  Activity, ArrowUpRight, Boxes, Check, ChevronDown, FolderKanban, Github, RefreshCw, ShieldCheck,
} from 'lucide-react';
import { Link } from 'react-router-dom';
import BackendStatus from '../components/BackendStatus.jsx';
import WorkspaceShell from '../components/WorkspaceShell.jsx';
import { useAuth } from '../context/AuthContext.jsx';
import { checkBackendHealth, getBackendInfo } from '../services/healthService.js';

function formatTime(value) {
  if (!value) return 'Not checked yet';
  return new Intl.DateTimeFormat(undefined, { hour: 'numeric', minute: '2-digit', second: '2-digit' }).format(value);
}

function formatDate(value = new Date()) {
  return new Intl.DateTimeFormat(undefined, { weekday: 'long', month: 'long', day: 'numeric', year: 'numeric' }).format(value).toUpperCase();
}

export default function Dashboard() {
  const { user } = useAuth();
  const [status, setStatus] = useState('connecting');
  const [info, setInfo] = useState(null);
  const [error, setError] = useState('');
  const [lastChecked, setLastChecked] = useState(null);
  const [checking, setChecking] = useState(false);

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
    <WorkspaceShell activeNav="Dashboard">
        <div className="page-content">
          <section className="welcome-row">
            <div><div className="eyebrow">{formatDate()}</div><h1>Welcome back, {user?.full_name?.split(/\s+/)[0]} <span>✦</span></h1><p>Here’s what’s happening with your workspace today.</p></div>
            <div className="dashboard-actions"><Link className="primary-button" to="/integrations/github"><Github size={16} />Connect GitHub</Link><button className="secondary-button" onClick={checkConnection} disabled={checking}><RefreshCw size={15} className={checking ? 'spin' : ''} />{checking ? 'Checking…' : 'Test connection'}</button></div>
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
                <Link className="step-item dashboard-connect-step" to="/integrations/github"><span className="step-number"><Github size={13} /></span><div><strong>Connect a repository</strong><small>Browse GitHub and import code into a project.</small></div><span className="step-tag dashboard-connect-tag">Connect now</span></Link>
                <div className="step-item"><span className="step-number">3</span><div><strong>Explore project insights</strong><small>Ask questions about requirements and delivery.</small></div><span className="step-tag">Coming soon</span></div>
              </div>
              <div className="setup-note"><span>✦</span><p>We’re building a clearer way to understand the software behind your projects.</p></div>
            </article>
          </section>

          <section className="activity-panel panel"><div className="activity-title"><div><div className="panel-kicker">RECENT ACTIVITY</div><h2>Workspace activity</h2></div><button className="filter-button">All activity <ChevronDown size={14} /></button></div><div className="empty-state"><div className="empty-icon"><Activity size={21} /></div><strong>No activity yet</strong><p>When your workspace starts connecting to projects, updates will appear here.</p></div></section>
          <footer className="page-footer"><span>© 2026 AI Functional Assistant</span><span><span className="live-dot" /> API {status === 'connected' ? 'operational' : status === 'connecting' ? 'checking' : 'unavailable'}</span></footer>
        </div>
    </WorkspaceShell>
  );
}
