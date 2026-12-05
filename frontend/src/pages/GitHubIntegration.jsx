import { useCallback, useEffect, useMemo, useState } from 'react';
import { Check, ExternalLink, Github, LockKeyhole, RefreshCw, Search, Unplug } from 'lucide-react';
import { useSearchParams } from 'react-router-dom';
import WorkspaceShell from '../components/WorkspaceShell.jsx';
import RepositoryProcessingDashboard from '../components/RepositoryProcessingDashboard.jsx';
import { beginGitHubConnection, associateGitHubRepository, disconnectGitHub, getConnectedRepositoryMetadata, getGitHubRepositories, getGitHubStatus } from '../services/githubService.js';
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

function parseGitHubRepositoryUrl(value) {
  try {
    const url = new URL(value.trim());
    if (url.protocol !== 'https:' || !['github.com', 'www.github.com'].includes(url.hostname.toLowerCase()) || url.username || url.password || url.port || url.search || url.hash) return null;
    const parts = url.pathname.split('/').filter(Boolean);
    if (parts.length !== 2) return null;
    const owner = parts[0];
    const repository = parts[1].replace(/\.git$/i, '');
    const partPattern = /^[A-Za-z0-9_.-]{1,100}$/;
    if (!partPattern.test(owner) || !partPattern.test(repository)) return null;
    return { owner, repository, url: `https://github.com/${owner}/${repository}` };
  } catch {
    return null;
  }
}

export default function GitHubIntegration() {
  const [searchParams, setSearchParams] = useSearchParams();
  const [connection, setConnection] = useState(null);
  const [repositories, setRepositories] = useState([]);
  const [savedRepositories, setSavedRepositories] = useState([]);
  const [activeSavedRepositoryId, setActiveSavedRepositoryId] = useState(null);
  const [page, setPage] = useState(1);
  const [hasNext, setHasNext] = useState(false);
  const [search, setSearch] = useState('');
  const [visibility, setVisibility] = useState('all');
  const [selectedRepository, setSelectedRepository] = useState(null);
  const [validationResult, setValidationResult] = useState(null);
  const [repositoryUrl, setRepositoryUrl] = useState('');
  const [loading, setLoading] = useState(true);
  const [loadingRepos, setLoadingRepos] = useState(false);
  const [connecting, setConnecting] = useState(false);
  const [associating, setAssociating] = useState(false);
  const [associationStage, setAssociationStage] = useState('');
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
      try {
        const metadataResult = await getConnectedRepositoryMetadata();
        const saved = metadataResult.repositories || [];
        setSavedRepositories(saved);
        setActiveSavedRepositoryId((current) => {
          if (saved.some((item) => item.id === current)) return current;
          const preferred = Number(window.localStorage.getItem('github.activeRepositoryId'));
          return saved.find((item) => item.id === preferred)?.id || null;
        });
      } catch (metadataError) {
        setError(errorMessage(metadataError));
      }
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
    if (!window.confirm('Disconnect GitHub? Saved repository metadata will be kept.')) return;
    setError('');
    setNotice('');
    try {
      await disconnectGitHub();
      setConnection({ connected: false, account: null, repository_count: 0 });
      setRepositories([]);
      setSelectedRepository(null);
      setRepositoryUrl('');
      setNotice('GitHub was disconnected. Saved repository metadata was kept.');
    } catch (requestError) {
      setError(errorMessage(requestError));
    }
  }

  function selectRepository(repository) {
    setSelectedRepository(repository);
    setValidationResult(null);
    setRepositoryUrl(repository.html_url || `https://github.com/${repository.owner}/${repository.name}`);
    setError('');
    setNotice('');
  }

  async function handleAssociateRepository(event) {
    event.preventDefault();
    setError('');
    setNotice('');
    const parsed = parseGitHubRepositoryUrl(repositoryUrl);
    if (!parsed) return setError('Enter a valid GitHub repository URL, such as https://github.com/owner/repository.');
    setAssociating(true);
    setAssociationStage('Verifying GitHub access and saving repository metadata…');
    try {
      const result = await associateGitHubRepository({
        owner: parsed.owner,
        repository: parsed.repository,
        repository_url: parsed.url,
      });
      const metadata = result.repository_metadata;
      setSelectedRepository({
        id: result.repository.id,
        owner: result.repository.owner,
        name: result.repository.name,
        html_url: result.repository.html_url,
      });
      setRepositoryUrl(result.repository.html_url);
      setValidationResult(metadata);
      setSavedRepositories((current) => [metadata, ...current.filter((item) => item.repository_id !== metadata.repository_id)]);
      setActiveSavedRepositoryId(metadata.id);
      window.localStorage.setItem('github.activeRepositoryId', String(metadata.id));
      if (result.processing_error) {
        setNotice(`${result.message} Repository metadata is saved.`);
        setError(`Repository processing did not start: ${result.processing_error}`);
      } else if (result.processing?.status === 'failed') {
        setNotice(`${result.message} The previous run is still failed; use Retry failed stage in the processing dashboard.`);
      } else {
        setNotice(`${result.message} Processing ${result.processing?.status === 'ready' ? 'is already complete' : 'has started'} for this repository.`);
      }
    } catch (requestError) {
      setError(errorMessage(requestError));
    } finally {
      setAssociating(false);
      setAssociationStage('');
    }
  }

  const filteredRepositories = useMemo(() => repositories.filter((repository) => {
    const searchMatch = `${repository.name} ${repository.owner} ${repository.description || ''}`.toLowerCase().includes(search.trim().toLowerCase());
    const visibilityMatch = visibility === 'all' || repository.visibility === visibility;
    return searchMatch && visibilityMatch;
  }), [repositories, search, visibility]);
  const parsedRepositoryUrl = useMemo(() => parseGitHubRepositoryUrl(repositoryUrl), [repositoryUrl]);
  const repositoryMetadata = validationResult;
  const activeSavedRepository = savedRepositories.find((item) => item.id === activeSavedRepositoryId);

  return (
    <WorkspaceShell githubConnection={connection}>
      <div className="page-content github-page workspace-content">
        <section className="welcome-row github-welcome workspace-hero">
          <div><div className="eyebrow">REPOSITORY WORKSPACE</div><h1>{connection?.connected ? 'Understand your codebase' : 'Turn your repository into answers'}</h1><p>Connect a GitHub repository. We’ll map its structure and functionality so your team can ask better questions.</p></div>
          {connection?.connected && <button className="secondary-button" type="button" onClick={handleDisconnect}><Unplug size={14} /> Disconnect</button>}
        </section>
        {error && <div className="project-alert" role="alert">{error}<button type="button" onClick={loadStatus}>Retry</button></div>}
        {notice && <div className="project-success" role="status">{notice}<button className="notice-dismiss" type="button" aria-label="Dismiss message" onClick={() => setNotice('')}>×</button></div>}
        {loading ? <div className="project-state"><span className="loading-spinner" /> Checking GitHub connection…</div> : connection?.connected ? <>
          <div className="workspace-connection-summary"><span className="workspace-connected-dot" /> GitHub connected <span className="workspace-summary-separator">·</span> {connection.repository_count} repositories available</div>
          <section className="github-list-section">
            <div className="github-list-heading"><div><div className="panel-kicker">STEP 1 · SELECT</div><h2>Choose a repository</h2></div><button className="secondary-button" type="button" onClick={() => loadRepositories()} disabled={loadingRepos}><RefreshCw size={14} className={loadingRepos ? 'spin' : ''} /> Refresh</button></div>
            <div className="github-toolbar"><div className="project-search"><Search size={16} /><input aria-label="Search repositories" value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Search repositories" /></div><select aria-label="Filter by visibility" value={visibility} onChange={(event) => setVisibility(event.target.value)}><option value="all">All visibility</option><option value="public">Public</option><option value="private">Private</option></select><span>{repositories.length} loaded</span></div>
            {loadingRepos && repositories.length === 0 ? <div className="project-state"><span className="loading-spinner" /> Loading repositories…</div> : filteredRepositories.length ? <div className="github-repo-grid">{filteredRepositories.map((repository) => {
              const isSelected = selectedRepository?.owner?.toLowerCase() === repository.owner?.toLowerCase() && selectedRepository?.name?.toLowerCase() === repository.name?.toLowerCase();
              return <article className={`github-repo-card ${isSelected ? 'github-repo-card-selected' : ''}`} key={repository.id}><div className="github-repo-top"><span className="github-repo-owner">{repository.owner}</span><span className={`visibility-badge visibility-${repository.visibility}`}>{repository.visibility === 'private' ? <LockKeyhole size={11} /> : <span className="visibility-dot" />}{repository.visibility}</span></div><h3>{repository.name}</h3><p>{repository.description || 'No repository description provided.'}</p><div className="github-repo-meta"><span>{repository.language || 'Language not specified'}</span><span>Updated {repository.updated_at ? new Date(repository.updated_at).toLocaleDateString() : '—'}</span></div><div className="github-repo-footer"><a href={repository.html_url} target="_blank" rel="noreferrer">View on GitHub <ExternalLink size={12} /></a><button className={isSelected ? 'secondary-button' : 'primary-button'} type="button" aria-pressed={isSelected} onClick={() => selectRepository(repository)}>{isSelected && <Check size={13} />}{isSelected ? 'Selected' : 'Select repository'}</button></div></article>;
            })}</div> : <div className="github-empty"><Github size={23} /><strong>{repositories.length ? 'No repositories match these filters' : 'No repositories available'}</strong><span>Check your GitHub App installation and repository permissions.</span></div>}
            {hasNext && <div className="github-load-more"><button className="secondary-button" type="button" disabled={loadingRepos} onClick={() => loadRepositories({ nextPage: page + 1, append: true })}>{loadingRepos ? 'Loading…' : 'Load more repositories'}</button></div>}
          </section>
          <section className="github-associate-panel panel">
            <div className="panel-kicker">STEP 2 · CONFIRM</div>
            <h2>Connect repository</h2>
            <p>Confirm the selected repository or paste a GitHub URL. We’ll verify access, save its metadata, and start preparing it for questions.</p>
            <form className="github-associate-form" onSubmit={handleAssociateRepository}>
              <label htmlFor="github-repository-url">GitHub repository URL</label>
              <input id="github-repository-url" type="text" autoComplete="url" spellCheck="false" required placeholder="https://github.com/owner/repository" value={repositoryUrl} onChange={(event) => { setRepositoryUrl(event.target.value); setSelectedRepository(null); setValidationResult(null); setNotice(''); }} />
              {selectedRepository && <div className="github-selection-summary">Selected: <strong>{selectedRepository.owner}/{selectedRepository.name}</strong></div>}
              {!selectedRepository && parsedRepositoryUrl && <div className="github-selection-summary">Repository detected: <strong>{parsedRepositoryUrl.owner}/{parsedRepositoryUrl.repository}</strong></div>}
              <button className="primary-button" type="submit" disabled={associating || !parsedRepositoryUrl}><Github size={15} />{associating ? 'Verifying repository…' : 'Confirm and analyze'}</button>
              {associating && <div className="import-progress" role="status"><span className="loading-spinner" /> {associationStage || 'Connecting repository…'}</div>}
            </form>
          </section>
          {repositoryMetadata && <section className="github-metadata-card panel" aria-live="polite">
            <div className="panel-kicker">VALIDATED REPOSITORY METADATA</div>
            <h2>{repositoryMetadata.full_name || `${repositoryMetadata.owner}/${repositoryMetadata.repository_name}`}</h2>
            <p>{repositoryMetadata.description || 'No repository description provided.'}</p>
            <div className="github-metadata-grid">
              <div><span>Repository ID</span><strong>{repositoryMetadata.repository_id}</strong></div>
              <div><span>Default branch</span><strong>{repositoryMetadata.default_branch}</strong></div>
              <div><span>Visibility</span><strong className={`visibility-badge visibility-${repositoryMetadata.visibility}`}>{repositoryMetadata.visibility}</strong></div>
              <div><span>Latest commit SHA</span><code title={repositoryMetadata.latest_commit_sha}>{repositoryMetadata.latest_commit_sha}</code></div>
              <div><span>Saved for</span><strong>Your account</strong></div>
            </div>
            <a href={repositoryMetadata.repository_url} target="_blank" rel="noreferrer">{repositoryMetadata.repository_url} <ExternalLink size={12} /></a>
          </section>}
          {savedRepositories.length > 0 && <section className="github-metadata-card panel">
            <div className="panel-kicker">YOUR REPOSITORIES</div>
            <h2>Switch repository</h2>
            <div className="github-saved-repositories">{savedRepositories.map((repository) => <article className="github-saved-repository panel" key={repository.id}>
              <div className="github-repo-top"><span className="github-repo-owner">{repository.owner}</span><span className={`visibility-badge visibility-${repository.visibility}`}>{repository.visibility}</span></div>
              <h3>{repository.repository_name}</h3><p>{repository.description || 'No repository description provided.'}</p>
              <div className="github-repo-meta"><span>Default branch: {repository.default_branch}</span><span>ID: {repository.repository_id}</span></div>
              <a className="github-saved-repository-link" href={repository.repository_url} target="_blank" rel="noreferrer">Open repository <ExternalLink size={12} /></a>
              <button className={repository.id === activeSavedRepositoryId ? 'secondary-button' : 'primary-button'} type="button"
                aria-pressed={repository.id === activeSavedRepositoryId}
                onClick={() => { setActiveSavedRepositoryId(repository.id); window.localStorage.setItem('github.activeRepositoryId', String(repository.id)); }}>
                {repository.id === activeSavedRepositoryId ? 'Selected workspace' : 'Analyze repository'}
              </button>
            </article>)}</div>
          </section>}
          {activeSavedRepository && <RepositoryProcessingDashboard key={activeSavedRepository.id} repository={activeSavedRepository}
            onChooseAnother={() => { setActiveSavedRepositoryId(null); window.localStorage.removeItem('github.activeRepositoryId'); }} />}
        </> : <section className="github-connect-panel panel workspace-connect-panel"><span className="github-connect-icon"><Github size={27} /></span><div className="eyebrow">START WITH GITHUB</div><h2>Connect your GitHub account</h2><p>Authorize access to repositories available to your GitHub account. Your GitHub credentials stay on the backend and are never sent to this browser.</p>{connection?.reauthorization_required && <div className="project-alert">Your previous GitHub authorization has expired or been revoked. Reconnect to continue.</div>}<button className="primary-button" type="button" onClick={handleConnect} disabled={connecting}><Github size={16} />{connecting ? 'Opening GitHub…' : 'Connect GitHub'}</button><small>Access follows the GitHub App permissions and installation.</small></section>}
      </div>
    </WorkspaceShell>
  );
}
