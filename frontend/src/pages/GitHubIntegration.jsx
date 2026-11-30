import { useCallback, useEffect, useMemo, useState } from 'react';
import { ExternalLink, Github, LockKeyhole, RefreshCw, Search, Unplug } from 'lucide-react';
import { Link, useSearchParams } from 'react-router-dom';
import WorkspaceShell from '../components/WorkspaceShell.jsx';
import { beginGitHubConnection, disconnectGitHub, getGitHubRepositories, getGitHubStatus } from '../services/githubService.js';
import '../github.css';

function errorMessage(error) {
  return error.response?.data?.message || error.userMessage || 'GitHub could not complete this request.';
}

function oauthFailureMessage(reason, detail) {
  if (reason === 'configuration') return 'GitHub server configuration is incomplete. Check the backend terminal and GitHub App environment settings.';
  if (reason === 'state') return 'GitHub returned an expired or already used sign-in state. Start Connect GitHub again.';
  if (reason === 'callback') return 'GitHub returned without an authorization code. Check the GitHub App callback URL and try again.';
  if (reason === 'account') return 'The signed-in application account could not be found. Sign in again and reconnect GitHub.';
  if (reason === 'storage') return 'GitHub authorized the app, but the connection could not be saved to the database.';
  return detail || 'GitHub authorization did not complete. Check the backend terminal for the OAuth stage and error.';
}

export default function GitHubIntegration() {
  const [searchParams, setSearchParams] = useSearchParams();
  const [connection, setConnection] = useState(null);
  const [repositories, setRepositories] = useState([]);
  const [page, setPage] = useState(1);
  const [hasNext, setHasNext] = useState(false);
  const [search, setSearch] = useState('');
  const [visibility, setVisibility] = useState('all');
  const [loading, setLoading] = useState(true);
  const [loadingRepos, setLoadingRepos] = useState(false);
  const [connecting, setConnecting] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  const loadRepositories = useCallback(async ({ nextPage = 1, append = false } = {}) => {
    setLoadingRepos(true);
    setError('');
    try {
      const result = await getGitHubRepositories(nextPage, 30);
      setRepositories((current) => append ? [...current, ...result.repositories] : result.repositories);
      setPage(result.page);
      setHasNext(result.has_next);
    } catch (requestError) {
      setError(errorMessage(requestError));
    } finally {
      setLoadingRepos(false);
    }
  }, []);

  const loadStatus = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const result = await getGitHubStatus();
      setConnection(result);
      if (result.connected) await loadRepositories();
      else setRepositories([]);
    } catch (requestError) {
      setError(errorMessage(requestError));
    } finally {
      setLoading(false);
    }
  }, [loadRepositories]);

  useEffect(() => {
    const result = searchParams.get('github');
    if (result === 'connected') setNotice('GitHub account connected. Your repositories are ready to browse.');
    else if (result === 'denied') setNotice('GitHub authorization was canceled. You can connect whenever you are ready.');
    else if (result === 'error') setError(oauthFailureMessage(searchParams.get('reason'), searchParams.get('detail')));
    if (result) setSearchParams({}, { replace: true });
    loadStatus();
  }, [loadStatus, searchParams, setSearchParams]);

  async function handleConnect() {
    setConnecting(true);
    setError('');
    try {
      const authorizationUrl = await beginGitHubConnection();
      window.location.assign(authorizationUrl);
    } catch (requestError) {
      setError(errorMessage(requestError));
      setConnecting(false);
    }
  }

  async function handleDisconnect() {
    if (!window.confirm('Disconnect GitHub? Existing repository imports linked to projects will be kept.')) return;
    setError('');
    setNotice('');
    try {
      await disconnectGitHub();
      setConnection({ connected: false, account: null, repository_count: 0 });
      setRepositories([]);
      setNotice('GitHub was disconnected. Existing project imports were kept.');
    } catch (requestError) {
      setError(errorMessage(requestError));
    }
  }

  const filteredRepositories = useMemo(() => repositories.filter((repository) => {
    const searchMatch = `${repository.name} ${repository.owner} ${repository.description || ''}`.toLowerCase().includes(search.trim().toLowerCase());
    const visibilityMatch = visibility === 'all' || repository.visibility === visibility;
    return searchMatch && visibilityMatch;
  }), [repositories, search, visibility]);

  return (
    <WorkspaceShell activeNav="GitHub" breadcrumb="GitHub integration">
      <div className="page-content github-page">
        <section className="welcome-row github-welcome">
          <div><div className="eyebrow">INTEGRATIONS</div><h1>GitHub</h1><p>Connect repositories to the projects you manage.</p></div>
          {connection?.connected && <button className="secondary-button" type="button" onClick={handleDisconnect}><Unplug size={14} /> Disconnect</button>}
        </section>
        {error && <div className="project-alert" role="alert">{error}<button type="button" onClick={loadStatus}>Retry</button></div>}
        {notice && <div className="project-success" role="status">{notice}<button className="notice-dismiss" type="button" aria-label="Dismiss message" onClick={() => setNotice('')}>×</button></div>}
        {loading ? <div className="project-state"><span className="loading-spinner" /> Checking GitHub connection…</div> : connection?.connected ? <>
          <section className="github-connected-card panel">
            <div className="github-connected-avatar">{connection.account?.avatar_url ? <img src={connection.account.avatar_url} alt="" /> : <Github size={22} />}</div>
            <div className="github-connected-copy"><span className="github-connected-label">CONNECTED ACCOUNT</span><strong>@{connection.account?.login}</strong><small>GitHub account authorization is active.</small></div>
            <div className="github-repo-total"><strong>{connection.repository_count}</strong><span>accessible repositories</span></div>
            <span className="status-pill status-connected">Connected</span>
          </section>
          <section className="github-list-section">
            <div className="github-list-heading"><div><div className="panel-kicker">REPOSITORIES</div><h2>Choose a repository</h2></div><button className="secondary-button" type="button" onClick={() => loadRepositories()} disabled={loadingRepos}><RefreshCw size={14} className={loadingRepos ? 'spin' : ''} /> Refresh</button></div>
            <div className="github-toolbar"><div className="project-search"><Search size={16} /><input aria-label="Search repositories" value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Search repositories" /></div><select aria-label="Filter by visibility" value={visibility} onChange={(event) => setVisibility(event.target.value)}><option value="all">All visibility</option><option value="public">Public</option><option value="private">Private</option></select><span>{repositories.length} loaded</span></div>
            {loadingRepos && repositories.length === 0 ? <div className="project-state"><span className="loading-spinner" /> Loading repositories…</div> : filteredRepositories.length ? <div className="github-repo-grid">{filteredRepositories.map((repository) => <article className="github-repo-card" key={repository.id}><div className="github-repo-top"><span className="github-repo-owner">{repository.owner}</span><span className={`visibility-badge visibility-${repository.visibility}`}>{repository.visibility === 'private' ? <LockKeyhole size={11} /> : <span className="visibility-dot" />}{repository.visibility}</span></div><h3>{repository.name}</h3><p>{repository.description || 'No repository description provided.'}</p><div className="github-repo-meta"><span>{repository.language || 'Language not specified'}</span><span>Updated {repository.updated_at ? new Date(repository.updated_at).toLocaleDateString() : '—'}</span></div><div className="github-repo-footer"><a href={repository.html_url} target="_blank" rel="noreferrer">View on GitHub <ExternalLink size={12} /></a><Link className="primary-button" to={`/integrations/github/repositories/${encodeURIComponent(repository.owner)}/${encodeURIComponent(repository.name)}`}>Select repository</Link></div></article>)}</div> : <div className="github-empty"><Github size={23} /><strong>{repositories.length ? 'No repositories match these filters' : 'No repositories available'}</strong><span>Check your GitHub App installation and repository permissions.</span></div>}
            {hasNext && <div className="github-load-more"><button className="secondary-button" type="button" disabled={loadingRepos} onClick={() => loadRepositories({ nextPage: page + 1, append: true })}>{loadingRepos ? 'Loading…' : 'Load more repositories'}</button></div>}
          </section>
        </> : <section className="github-connect-panel panel"><span className="github-connect-icon"><Github size={30} /></span><div className="eyebrow">REPOSITORY ACCESS</div><h2>Connect your GitHub account</h2><p>Authorize the assistant to list and read the repositories available to your GitHub account. GitHub credentials stay on the backend and are never sent to this browser.</p>{connection?.reauthorization_required && <div className="project-alert">Your previous GitHub authorization has expired or been revoked. Reconnect to continue.</div>}<button className="primary-button" type="button" onClick={handleConnect} disabled={connecting}><Github size={16} />{connecting ? 'Redirecting to GitHub…' : 'Connect GitHub'}</button><small>Repository access is limited by the GitHub App permissions and installation.</small></section>}
      </div>
    </WorkspaceShell>
  );
}
