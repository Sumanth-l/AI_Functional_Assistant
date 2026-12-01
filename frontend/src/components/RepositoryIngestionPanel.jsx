import { useCallback, useEffect, useState } from 'react';
import { AlertCircle, CheckCircle2, ChevronDown, ChevronRight, FileCode2, RefreshCw } from 'lucide-react';
import {
  getGitHubBranches,
  getRepositoryFile,
  getRepositoryFiles,
  getRepositoryIngestionStatus,
  startRepositoryIngestion,
} from '../services/githubService.js';

const ACTIVE_STATES = new Set(['preparing', 'fetching_tree', 'downloading', 'saving']);
const STAGE_LABELS = {
  preparing_repository: 'Preparing repository',
  fetching_file_structure: 'Fetching file structure',
  downloading_source_files: 'Downloading source files',
  saving_source_files: 'Saving files to PostgreSQL',
  completed: 'Completed',
  failed: 'Failed',
};

function formatBytes(value = 0) {
  if (value < 1024) return `${value} B`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`;
  return `${(value / (1024 * 1024)).toFixed(2)} MB`;
}

function getErrorMessage(error) {
  return error.response?.data?.message || error.userMessage || 'Repository ingestion could not be completed.';
}

export default function RepositoryIngestionPanel({ repository }) {
  const [ingestion, setIngestion] = useState(null);
  const [branches, setBranches] = useState([]);
  const [branchName, setBranchName] = useState(repository.selected_branch || repository.default_branch);
  const [files, setFiles] = useState([]);
  const [hasNext, setHasNext] = useState(false);
  const [filePage, setFilePage] = useState(1);
  const [selectedFile, setSelectedFile] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const loadStatus = useCallback(async () => {
    try {
      const value = await getRepositoryIngestionStatus(repository.id);
      setIngestion(value);
      setError('');
    } catch (requestError) {
      setError(getErrorMessage(requestError));
    }
  }, [repository.id]);

  const loadFiles = useCallback(async (page = 1, append = false) => {
    setBusy(true);
    try {
      const result = await getRepositoryFiles(repository.id, page, 100);
      setFiles((current) => append ? [...current, ...result.files] : result.files);
      setFilePage(result.page);
      setHasNext(result.has_next);
    } catch (requestError) {
      setError(getErrorMessage(requestError));
    } finally {
      setBusy(false);
    }
  }, [repository.id]);

  useEffect(() => {
    loadStatus();
    getGitHubBranches(repository.owner, repository.repository_name)
      .then((result) => {
        const availableBranches = result.branches || [];
        setBranches(availableBranches);
        setBranchName((current) => availableBranches.some((branch) => branch.name === current)
          ? current
          : availableBranches[0]?.name || repository.default_branch);
      })
      .catch((requestError) => setError(getErrorMessage(requestError)));
  }, [loadStatus, repository.owner, repository.repository_name, repository.default_branch]);

  useEffect(() => {
    if (!ingestion || !ACTIVE_STATES.has(ingestion.ingestion_status)) return undefined;
    const timer = window.setInterval(loadStatus, 1500);
    return () => window.clearInterval(timer);
  }, [ingestion?.ingestion_status, loadStatus]);

  useEffect(() => {
    if (ingestion?.ingestion_status === 'completed') loadFiles();
  }, [ingestion?.ingestion_status, loadFiles]);

  async function startIngestion() {
    setError('');
    setFiles([]);
    setSelectedFile(null);
    setBusy(true);
    try {
      const result = await startRepositoryIngestion(repository.id, branchName);
      setIngestion(result.ingestion);
    } catch (requestError) {
      setError(getErrorMessage(requestError));
      await loadStatus();
    } finally {
      setBusy(false);
    }
  }

  async function openFile(file) {
    setSelectedFile({ ...file, loading: true });
    try {
      const result = await getRepositoryFile(repository.id, file.id);
      setSelectedFile(result);
    } catch (requestError) {
      setError(getErrorMessage(requestError));
      setSelectedFile(null);
    }
  }

  const isActive = ACTIVE_STATES.has(ingestion?.ingestion_status);

  return (
    <section className="repository-ingestion" aria-label={`Source ingestion for ${repository.full_name}`}>
      <div className="repository-ingestion-heading">
        <div>
          <strong>Repository source files</strong>
          <span>Branch: {ingestion?.branch_name || branchName}</span>
        </div>
        {branches.length > 1 && <select className="repository-branch-select" aria-label={`Branch for ${repository.full_name}`} value={branchName} onChange={(event) => setBranchName(event.target.value)} disabled={isActive}>
          {branches.map((branch) => <option key={branch.name} value={branch.name}>{branch.name}{branch.name === repository.default_branch ? ' (default)' : ''}</option>)}
        </select>}
        <button className="secondary-button" type="button" onClick={startIngestion} disabled={busy || isActive}>
          <RefreshCw size={14} className={isActive ? 'spin' : ''} />
          {isActive ? 'Ingesting…' : ingestion?.ingestion_status === 'completed' ? 'Ingest latest changes' : ingestion?.ingestion_status === 'failed' ? 'Retry ingestion' : 'Ingest repository'}
        </button>
      </div>

      {error && <div className="repository-ingestion-error" role="alert"><AlertCircle size={14} />{error}</div>}
      {ingestion && <div className="repository-ingestion-status" aria-live="polite">
        <div className="repository-ingestion-stage">
          {ingestion.ingestion_status === 'completed' ? <CheckCircle2 size={15} /> : isActive ? <span className="loading-spinner" /> : <FileCode2 size={15} />}
          <span>{STAGE_LABELS[ingestion.ingestion_stage] || (ingestion.ingestion_status === 'not_started' ? 'Ready to ingest' : ingestion.ingestion_status)}</span>
          {isActive && <strong>{ingestion.progress_percent || 0}%</strong>}
        </div>
        {isActive && <progress max="100" value={ingestion.progress_percent || 0} aria-label="Ingestion progress" />}
        {ingestion.ingestion_status === 'failed' && ingestion.error_message && <p className="repository-ingestion-error-text">{ingestion.error_message}</p>}
        {(ingestion.ingestion_status === 'completed' || isActive) && <div className="repository-ingestion-stats">
          <span><strong>{ingestion.files_discovered}</strong> discovered</span>
          <span><strong>{ingestion.files_supported}</strong> supported</span>
          <span><strong>{ingestion.files_downloaded}</strong> downloaded</span>
          <span><strong>{ingestion.files_skipped}</strong> skipped</span>
          <span><strong>{ingestion.files_saved}</strong> saved</span>
          <span><strong>{formatBytes(ingestion.total_source_bytes)}</strong> source size</span>
        </div>}
      </div>}

      {ingestion?.ingestion_status === 'completed' && branchName === ingestion.branch_name && <div className="repository-file-browser">
        <div className="repository-file-browser-heading"><strong>Ingested files</strong><span>{files.length} shown</span></div>
        {files.length === 0 ? <p className="repository-file-empty">No supported text files were found in this branch.</p> : <div className="repository-file-browser-body">
          <ul className="repository-file-list" aria-label="Repository files">
            {files.map((file) => <li key={file.id}>
              <button type="button" className={selectedFile?.id === file.id ? 'repository-file-selected' : ''} onClick={() => openFile(file)}>
                {selectedFile?.id === file.id ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
                <span>{file.file_path}</span>
                <small>{file.language}</small>
              </button>
            </li>)}
          </ul>
          <div className="repository-file-content">
            {selectedFile ? <>
              <div className="repository-file-content-heading"><strong>{selectedFile.file_path}</strong><span>{selectedFile.loading ? 'Loading…' : formatBytes(selectedFile.file_size)}</span></div>
              {selectedFile.loading ? <div className="project-state"><span className="loading-spinner" /> Loading file…</div> : <pre><code>{selectedFile.file_content}</code></pre>}
            </> : <div className="repository-file-placeholder"><FileCode2 size={22} /><span>Select a file to view its stored contents.</span></div>}
          </div>
        </div>}
        {hasNext && <button className="secondary-button repository-load-more" type="button" disabled={busy} onClick={() => loadFiles(filePage + 1, true)}>{busy ? 'Loading…' : 'Load more files'}</button>}
      </div>}
    </section>
  );
}
