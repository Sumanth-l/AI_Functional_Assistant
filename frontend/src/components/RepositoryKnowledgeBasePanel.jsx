import { useCallback, useEffect, useState } from 'react';
import { AlertCircle, Database, FileCode2, Search, Sparkles } from 'lucide-react';
import { getRepositoryFile, getRepositoryFiles, getRepositoryKnowledgeStatus, searchRepositoryKnowledge, startRepositoryKnowledgeBuild } from '../services/githubService.js';

const ACTIVE = new Set(['queued', 'processing']);
const FUNCTIONAL_TYPES = new Set(['functional_feature', 'business_rule', 'user_role', 'workflow', 'workflow_step', 'module_relationship', 'application_overview']);
const STAGE_LABELS = {
  queued: 'Queued',
  rate_limited: 'Temporarily rate limited; retry scheduled',
  quota_paused: 'Embedding paused because quota is exhausted',
  paused: 'Embedding paused because quota is exhausted',
  chunking_source_and_functional_evidence: 'Preparing source and functional chunks',
  saving_hierarchical_chunks: 'Saving searchable chunks',
  generating_embeddings: 'Generating semantic embeddings',
  waiting_for_embedding_provider: 'Chunks saved; waiting for embedding provider',
  embedding_provider_error: 'Embedding provider error',
  completed: 'Knowledge base ready',
  partial: 'Knowledge base ready with some embedding failures',
  failed: 'Build failed',
};

function requestMessage(error) {
  return error.response?.data?.message || error.userMessage || 'Knowledge base request failed.';
}

export default function RepositoryKnowledgeBasePanel({ repository, technicalAnalysis }) {
  const [build, setBuild] = useState(null);
  const [stats, setStats] = useState(null);
  const [busy, setBusy] = useState(false);
  const [question, setQuestion] = useState('');
  const [searching, setSearching] = useState(false);
  const [searchResult, setSearchResult] = useState(null);
  const [error, setError] = useState('');
  const [source, setSource] = useState(null);

  const refresh = useCallback(async () => {
    try {
      const response = await getRepositoryKnowledgeStatus(repository.id);
      setBuild(response.build);
      setStats(response.statistics);
      setError('');
    } catch (requestError) {
      setError(requestMessage(requestError));
    }
  }, [repository.id]);

  useEffect(() => { refresh(); }, [refresh]);
  useEffect(() => {
    if (!ACTIVE.has(build?.status)) return undefined;
    const timer = window.setInterval(refresh, 1700);
    return () => window.clearInterval(timer);
  }, [build?.status, refresh]);

  async function buildKnowledgeBase() {
    setBusy(true);
    setError('');
    try {
      const response = await startRepositoryKnowledgeBuild(repository.id, Boolean(build));
      setBuild(response.build);
      await refresh();
    } catch (requestError) {
      setError(requestMessage(requestError));
    } finally {
      setBusy(false);
    }
  }

  async function submitSearch(event) {
    event.preventDefault();
    if (!question.trim()) return;
    setSearching(true);
    setError('');
    try {
      setSearchResult(await searchRepositoryKnowledge(repository.id, question.trim()));
    } catch {
      setError("I couldn't retrieve an answer right now. Please try again.");
      setSearchResult(null);
    } finally {
      setSearching(false);
    }
  }

  async function inspectSource(result) {
    if (!result.file_path || !result.start_line) return;
    setError('');
    try {
      const listing = await getRepositoryFiles(repository.id, 1, 100, result.file_path);
      const file = listing.files?.find((row) => row.file_path === result.file_path);
      if (!file) throw new Error(`Stored source file not found: ${result.file_path}`);
      const detail = await getRepositoryFile(repository.id, file.id);
      const lines = (detail.file_content || '').split(/\r?\n/);
      const first = Math.max(1, result.start_line - 4);
      const last = Math.min(lines.length, Math.max(result.end_line || result.start_line, result.start_line) + 4, first + 79);
      setSource({ path: result.file_path, first, start: result.start_line, end: result.end_line || result.start_line,
        lines: lines.slice(first - 1, last) });
    } catch (requestError) {
      setError(requestError.message || requestMessage(requestError));
    }
  }

  const canBuild = technicalAnalysis?.status === 'completed' && Boolean(technicalAnalysis.commit_sha);
  const hasChunks = (stats?.source_code_chunks || 0) + (stats?.functional_knowledge_chunks || 0) > 0;

  return <section className="repository-knowledge-panel" aria-label={`Knowledge base for ${repository.full_name}`}>
    <header className="knowledge-heading">
      <div><strong><Database size={15} /> Repository knowledge base</strong><span>Hybrid search across source code and verified functional evidence.</span></div>
      <button className="secondary-button" type="button" onClick={buildKnowledgeBase} disabled={!canBuild || busy || ACTIVE.has(build?.status)}>
        <Sparkles size={14} />{ACTIVE.has(build?.status) ? 'Indexing…' : build ? 'Rebuild / resume' : 'Build knowledge base'}
      </button>
    </header>
    {!canBuild && <p className="knowledge-hint">Complete technical analysis for the ingested commit before building the knowledge base.</p>}
    {error && <div className="repository-ingestion-error" role="alert"><AlertCircle size={14} />{error}</div>}
    {build && <>
      <div className="knowledge-progress" aria-live="polite"><span>{STAGE_LABELS[build.stage] || STAGE_LABELS[build.status] || build.stage || build.status}</span><code title={build.commit_sha}>{build.commit_sha?.slice(0, 12)} · v{build.version}</code>{ACTIVE.has(build.status) && <strong>{build.progress}%</strong>}</div>
      {ACTIVE.has(build.status) && <progress max="100" value={build.progress || 0} aria-label="Knowledge indexing progress" />}
      {build.error_message && <p className={['waiting_for_provider', 'paused'].includes(build.status) ? 'knowledge-provider-note' : 'repository-analysis-error'}>{build.error_message}</p>}
    </>}
    {stats && <div className="knowledge-stats">
      <span><strong>{stats.source_code_chunks}</strong> source chunks</span><span><strong>{stats.functional_knowledge_chunks}</strong> functional chunks</span>
      <span><strong>{stats.embeddings_generated}</strong> embeddings</span><span><strong>{stats.failed_chunks}</strong> failed</span>
      <span><strong>{stats.pending_chunks || 0}</strong> pending</span>
      {!!stats.rate_limited_chunks && <span><strong>{stats.rate_limited_chunks}</strong> rate-limited</span>}
      <span>Embedding <strong>{stats.embedding_provider === 'ollama' ? 'Ollama' : 'OpenAI-compatible provider'}</strong> · {stats.embedding_model} ({stats.embedding_dimensions}d)</span>
      <span>Answer model <strong>{stats.answer_model}</strong></span><span>Reranker <strong>{stats.reranker_model}</strong></span>
      <span>Indexed commit <code>{stats.commit_sha?.slice(0, 12) || '—'}</code></span>
    </div>}
    {stats?.embedding_provider === 'ollama' && stats.ollama_connection && <p className={stats.ollama_connection.connected && stats.ollama_connection.model_available ? 'knowledge-ollama-ready' : 'knowledge-provider-note'} role="status">
      Ollama: <strong>{stats.ollama_connection.connected ? 'Connected' : 'Unavailable'}</strong>
      {' · '}embedding model <strong>{stats.ollama_connection.model_available ? 'available' : 'not available'}</strong>
      {stats.ollama_connection.message && <> · {stats.ollama_connection.message}</>}
    </p>}
    {stats && !stats.embedding_provider_configured && build?.status !== 'waiting_for_provider' && <p className="knowledge-provider-note">
      The embedding provider is not configured. {stats.embedding_provider === 'ollama' ? <>Set <code>OLLAMA_BASE_URL</code> and <code>RAG_EMBEDDING_MODEL</code> in the backend environment.</> : <>Configure the backend embedding endpoint and API key.</>} Keyword search remains available for saved chunks.
    </p>}
    {stats && !stats.reranker_provider_configured && <p className="knowledge-provider-note">
      The optional reranker is not configured. Search results will use retrieval ranking without reranking.
    </p>}
    {hasChunks && <>
      <form className="knowledge-search-form" onSubmit={submitSearch}>
        <label htmlFor={`knowledge-question-${repository.id}`}>Search repository knowledge</label>
        <div><input id={`knowledge-question-${repository.id}`} value={question} onChange={(event) => setQuestion(event.target.value)} placeholder="How is a task assigned to a user?" maxLength={2000} />
          <button className="primary-button" type="submit" disabled={searching || !question.trim()}><Search size={14} />{searching ? 'Searching…' : 'Search'}</button></div>
      </form>
      {searchResult && <section className="knowledge-results" aria-live="polite">
        <p className="repository-generated-answer">{searchResult.answer}</p>
        {!!searchResult.results?.length && <details className="answer-evidence-details">
          <summary>View supporting evidence</summary>
          <div className="answer-evidence-sources">{searchResult.results.map((result, index) => <article className="knowledge-result-card" key={`${result.id}-${index}`}>
            {result.entity_name && <h4>{result.entity_name}</h4>}
            <div className="knowledge-source"><FileCode2 size={13} /><code>{result.file_path || 'Functional analysis evidence'}{result.start_line ? `:${result.start_line}${result.end_line > result.start_line ? `?${result.end_line}` : ''}` : ''}</code>
              {result.start_line && <button type="button" onClick={() => inspectSource(result)}>Inspect source</button>}</div>
            <pre>{result.original_content}</pre>
          </article>)}</div>
        </details>}
      </section>}
    </>}
    {source && <div className="functional-source-backdrop" role="presentation" onClick={() => setSource(null)}><section className="functional-source-modal" role="dialog" aria-modal="true" aria-label={`Source ${source.path}`} onClick={(event) => event.stopPropagation()}>
      <header><strong>{source.path}:{source.start}{source.end > source.start ? `–${source.end}` : ''}</strong><button type="button" onClick={() => setSource(null)}>Close</button></header>
      <pre>{source.lines.map((line, index) => <code className={source.first + index >= source.start && source.first + index <= source.end ? 'highlight' : ''} key={source.first + index}><span>{source.first + index}</span>{line || ' '}{'\n'}</code>)}</pre>
    </section></div>}
  </section>;
}
