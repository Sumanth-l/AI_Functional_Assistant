import { useCallback, useEffect, useState } from 'react';
import { AlertCircle, Boxes, Braces, Database, RefreshCw } from 'lucide-react';
import { getRepositoryAnalysis, getRepositoryAnalysisStatus, getRepositoryEntities, getRepositoryIngestionStatus, getRepositoryModules, startRepositoryAnalysis } from '../services/githubService.js';
import RepositoryFunctionalAnalysisPanel from './RepositoryFunctionalAnalysisPanel.jsx';
import RepositoryKnowledgeBasePanel from './RepositoryKnowledgeBasePanel.jsx';

const ACTIVE = new Set(['queued', 'processing']);
const ACTIVE_INGESTION = new Set(['preparing', 'fetching_tree', 'downloading', 'saving']);
const LABELS = { queued: 'Queued', processing: 'Analyzing source files', completed: 'Analysis complete', failed: 'Analysis failed' };

function errorText(error) {
  return error.response?.data?.message || error.userMessage || 'Repository analysis could not be loaded.';
}

export default function RepositoryAnalysisPanel({ repository }) {
  const [analysis, setAnalysis] = useState(null);
  const [ingestion, setIngestion] = useState(null);
  const [modules, setModules] = useState([]);
  const [entities, setEntities] = useState([]);
  const [selectedModule, setSelectedModule] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  const refresh = useCallback(async () => {
    try {
      const latestIngestion = await getRepositoryIngestionStatus(repository.id);
      setIngestion(latestIngestion);
      const commitSha = latestIngestion?.commit_sha || repository.last_imported_commit_sha;
      const status = await getRepositoryAnalysisStatus(repository.id, commitSha);
      setAnalysis(status);
      if (status?.status === 'completed') {
        const [detail, moduleRows, entityPage] = await Promise.all([
          getRepositoryAnalysis(repository.id, status.commit_sha),
          getRepositoryModules(repository.id, status.commit_sha),
          getRepositoryEntities(repository.id, { commit_sha: status.commit_sha, per_page: 100 }),
        ]);
        setAnalysis(detail);
        setModules(moduleRows);
        setEntities(entityPage.entities || []);
      }
      setError('');
    } catch (requestError) {
      if (requestError.response?.status !== 404 && requestError.response?.status !== 409) setError(errorText(requestError));
      else setAnalysis(null);
    }
  }, [repository.id, repository.last_imported_commit_sha]);

  useEffect(() => { refresh(); }, [refresh, repository.last_imported_commit_sha]);
  useEffect(() => {
    if (!ACTIVE.has(analysis?.status) && !ACTIVE_INGESTION.has(ingestion?.ingestion_status)) return undefined;
    const timer = window.setInterval(refresh, 1300);
    return () => window.clearInterval(timer);
  }, [analysis?.status, ingestion?.ingestion_status, refresh]);

  async function analyze() {
    setBusy(true);
    setError('');
    try {
      const result = await startRepositoryAnalysis(repository.id, analysis?.status === 'completed');
      setAnalysis(result.analysis);
      if (result.analysis?.status === 'completed') await refresh();
    } catch (requestError) {
      setError(errorText(requestError));
    } finally {
      setBusy(false);
    }
  }

  async function chooseModule(module) {
    setSelectedModule(module);
    try {
      const result = await getRepositoryEntities(repository.id, { commit_sha: analysis.commit_sha, module_id: module.id, per_page: 100 });
      setEntities(result.entities || []);
    } catch (requestError) { setError(errorText(requestError)); }
  }

  const completedCommit = ingestion?.ingestion_status === 'completed' ? ingestion.commit_sha : null;
  const canAnalyze = Boolean(completedCommit || (repository.ingestion_status === 'completed' && repository.last_imported_commit_sha));
  return (
    <section className="repository-analysis" aria-label={`Code structure analysis for ${repository.full_name}`}>
      <div className="repository-analysis-heading">
        <div><strong>Code structure analysis</strong><span>Static parsing of the ingested commit. Repository code is never executed.</span></div>
        <button className="secondary-button" type="button" onClick={analyze} disabled={!canAnalyze || busy || ACTIVE.has(analysis?.status)}>
          <RefreshCw size={14} className={ACTIVE.has(analysis?.status) ? 'spin' : ''} />
          {ACTIVE.has(analysis?.status) ? 'Analyzing…' : analysis?.status === 'completed' ? 'Reanalyze commit' : analysis?.status === 'failed' ? 'Retry analysis' : 'Analyze repository'}
        </button>
      </div>
      {!canAnalyze && <p className="repository-analysis-hint">Ingest this repository before starting code analysis.</p>}
      {error && <div className="repository-ingestion-error" role="alert"><AlertCircle size={14} />{error}</div>}
      {analysis && <>
        <div className="repository-analysis-progress" aria-live="polite">
          <span>{LABELS[analysis.status] || analysis.stage || analysis.status}</span>
          <code title={analysis.commit_sha}>{analysis.commit_sha?.slice(0, 12)}</code>
          {ACTIVE.has(analysis.status) && <strong>{analysis.progress || 0}%</strong>}
        </div>
        {ACTIVE.has(analysis.status) && <progress max="100" value={analysis.progress || 0} aria-label="Analysis progress" />}
        {analysis.status === 'failed' && analysis.error_message && <p className="repository-analysis-error">{analysis.error_message}</p>}
        {analysis.status === 'completed' && <>
          <div className="repository-analysis-stats">
            <span><strong>{analysis.analyzed_files}</strong> source files analyzed</span>
            <span><strong>{analysis.total_functions}</strong> functions and methods</span>
            <span><strong>{analysis.total_classes}</strong> classes and models</span>
            <span><strong>{analysis.module_count}</strong> modules</span>
            {analysis.failed_files > 0 && <span><strong>{analysis.failed_files}</strong> files need parser review</span>}
          </div>
          <div className="repository-analysis-grid">
            <section className="analysis-card"><h4><Braces size={14} /> Languages</h4>
              {Object.keys(analysis.language_counts || {}).length ? Object.entries(analysis.language_counts).map(([name, count]) => <div className="analysis-row" key={name}><span>{name}</span><strong>{count}</strong></div>) : <p>No supported language files found.</p>}
            </section>
            <section className="analysis-card"><h4><Boxes size={14} /> Frameworks and technologies</h4>
              {analysis.technologies?.length ? analysis.technologies.map((technology) => <div className="analysis-tech" key={technology.name}><strong>{technology.name}</strong><small>{technology.evidence.map((item) => `${item.file_path}:${item.line}`).join(', ')}</small></div>) : <p>No framework or technology usage was confirmed by source evidence.</p>}
            </section>
            <section className="analysis-card analysis-wide"><h4><Database size={14} /> API routes and database models</h4>
              <div className="analysis-entity-columns"><div><strong>API routes ({analysis.api_routes?.length || 0})</strong>{analysis.api_routes?.length ? analysis.api_routes.map((item) => <div key={item.id}><span>{item.name}</span><small>{item.file_path}:{item.line_start}</small></div>) : <p>None extracted.</p>}</div>
                <div><strong>Database models and tables ({analysis.database_models?.length || 0})</strong>{analysis.database_models?.length ? analysis.database_models.map((item) => <div key={item.id}><span>{item.name}</span><small>{item.file_path}:{item.line_start}</small></div>) : <p>None extracted.</p>}</div></div>
            </section>
          </div>
          <section className="repository-module-browser"><div className="repository-module-heading"><strong>Modules and source evidence</strong><span>Each module comes from a folder and lists its stored evidence files.</span></div>
            <div className="repository-module-layout"><ul className="repository-module-list">{modules.map((module) => <li key={module.id}><button type="button" className={selectedModule?.id === module.id ? 'selected' : ''} onClick={() => chooseModule(module)}><span>{module.name}</span><small>{module.evidence_files.length} files</small></button></li>)}</ul>
              <div className="repository-module-details">{selectedModule ? <><strong>{selectedModule.name}</strong><p>{selectedModule.evidence_files.join(' · ')}</p></> : <p>Select a module to see its files and extracted entities.</p>}
                {entities.length ? <ul>{entities.map((entity) => <li key={entity.id}><code>{entity.entity_type}</code><strong>{entity.name}</strong><span title={entity.file_path}>{entity.file_path}:{entity.line_start}{entity.line_end > entity.line_start ? `–${entity.line_end}` : ''}</span></li>)}</ul> : selectedModule && <p>No entities were extracted from the selected module.</p>}
              </div></div>
          </section>
          {!!analysis.file_results?.length && analysis.file_results.some((file) => file.status !== 'parsed') && <details className="analysis-file-results"><summary>Files requiring attention ({analysis.file_results.filter((file) => file.status !== 'parsed').length})</summary>{analysis.file_results.filter((file) => file.status !== 'parsed').map((file) => <p key={file.file_path}><code>{file.file_path}</code> · {file.status}{file.error ? `: ${file.error}` : ''}</p>)}</details>}
          <RepositoryFunctionalAnalysisPanel repository={repository} technicalAnalysis={analysis} />
          <RepositoryKnowledgeBasePanel repository={repository} technicalAnalysis={analysis} />
        </>}
      </>}
    </section>
  );
}
