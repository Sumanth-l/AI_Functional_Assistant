import { useCallback, useEffect, useRef, useState } from 'react';
import { AlertCircle, CheckCircle2, Circle, LoaderCircle, Search } from 'lucide-react';
import { getRepositoryProcessingStatus, searchRepositoryKnowledge, startRepositoryProcessing } from '../services/githubService.js';

const STAGES = [
  { id: 'metadata', label: 'Validate repository metadata' },
  { id: 'ingestion', label: 'Ingest source files' },
  { id: 'code_analysis', label: 'Analyze code structure' },
  { id: 'functional_analysis', label: 'Analyze application functionality' },
  { id: 'knowledge_base', label: 'Build local Ollama knowledge index' },
];

function stageMetric(stage) {
  const metrics = stage?.metrics || {};
  if (metrics.embeddings_generated != null) {
    const total = metrics.embeddable_chunks;
    const totalText = total != null ? ` of ${total} embeddable chunks` : '';
    const pendingText = metrics.pending_embeddings ? ` · ${metrics.pending_embeddings} pending` : '';
    const processingText = metrics.processing_embeddings ? ` · ${metrics.processing_embeddings} processing` : '';
    const limitedText = metrics.rate_limited_embeddings ? ` · ${metrics.rate_limited_embeddings} rate-limited` : '';
    const failedText = metrics.failed_embeddings ? ` · ${metrics.failed_embeddings} failed` : '';
    return `${metrics.embeddings_generated} embeddings generated${totalText}${pendingText}${processingText}${limitedText}${failedText}`;
  }
  if (metrics.files_discovered != null || metrics.files_processed != null) {
    return `${metrics.files_processed || 0} of ${metrics.files_discovered || 0} files processed`;
  }
  if (metrics.functions_identified != null) return `${metrics.functions_identified} functions identified`;
  if (metrics.features_extracted != null) return `${metrics.features_extracted} features, ${metrics.business_rules || 0} rules, ${metrics.workflows || 0} workflows`;
  return null;
}

function StageIcon({ status }) {
  if (status === 'completed') return <CheckCircle2 size={17} className="processing-icon-completed" />;
  if (status === 'in_progress') return <LoaderCircle size={17} className="processing-icon-active spin" />;
  if (status === 'failed') return <AlertCircle size={17} className="processing-icon-failed" />;
  return <Circle size={17} className="processing-icon-waiting" />;
}

export default function RepositoryProcessingDashboard({ repository }) {
  const [processing, setProcessing] = useState(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [retrying, setRetrying] = useState(false);
  const [question, setQuestion] = useState('');
  const [asking, setAsking] = useState(false);
  const [answerEvidence, setAnswerEvidence] = useState(null);
  const [ollamaInfo, setOllamaInfo] = useState(null);
  const refreshInFlight = useRef(false);

  const refresh = useCallback(async ({ startIfMissing = false } = {}) => {
    if (refreshInFlight.current) return;
    refreshInFlight.current = true;
    try {
      const response = await getRepositoryProcessingStatus(repository.id);
      setProcessing(response.processing);
      setOllamaInfo(response.ollama_connection ? { ...response.ollama_connection,
        embedding_model: response.embedding_model, embedding_dimensions: response.embedding_dimensions,
        answer_model: response.answer_model } : null);
      setError('');
      if (!response.processing && startIfMissing) {
        const run = await startRepositoryProcessing(repository.id);
        setProcessing(run);
      }
    } catch (requestError) {
      setError(requestError.userMessage || requestError.response?.data?.message ||
        'The Flask server cannot be reached. Check that it is running, then retry.');
    } finally {
      refreshInFlight.current = false;
      setLoading(false);
    }
  }, [repository.id]);

  useEffect(() => { refresh({ startIfMissing: true }); }, [refresh]);
  useEffect(() => {
    if (!['queued', 'processing'].includes(processing?.status)) return undefined;
    const timer = window.setInterval(() => refresh(), 5000);
    return () => window.clearInterval(timer);
  }, [processing?.status, refresh]);

  async function retryFailedStage() {
    setRetrying(true);
    setError('');
    try {
      setProcessing(await startRepositoryProcessing(repository.id, true));
    } catch (requestError) {
      setError(requestError.userMessage || requestError.response?.data?.message || 'The failed stage could not be retried.');
    } finally {
      setRetrying(false);
    }
  }

  async function askQuestion(event) {
    event.preventDefault();
    if (!question.trim()) return;
    setAsking(true);
    setError('');
    setAnswerEvidence(null);
    try {
      setAnswerEvidence(await searchRepositoryKnowledge(repository.id, question.trim()));
    } catch {
      setError("I couldn't retrieve an answer right now. Please try again.");
    } finally {
      setAsking(false);
    }
  }

  const stages = processing?.stages || {};
  const current = STAGES.find((item) => item.id === processing?.current_stage);

  return <section className="repository-processing-dashboard" aria-label={`Processing ${repository.full_name}`}>
    <header className="processing-dashboard-header">
      <div><span className="panel-kicker">REPOSITORY READINESS</span><h3>{repository.full_name}</h3>
        <p>Preparing this commit before enabling repository questions.</p></div>
      {processing?.commit_sha && <code title={processing.commit_sha}>{processing.commit_sha.slice(0, 12)}</code>}
    </header>
    {error && <div className="repository-ingestion-error" role="alert"><AlertCircle size={15} />{error}
      <button type="button" className="text-button" onClick={() => refresh({ startIfMissing: true })}>Retry status check</button>
    </div>}
    {ollamaInfo && <aside className={`ollama-connection ${ollamaInfo.connected && ollamaInfo.model_available && ollamaInfo.answer_model_available ? 'is-ready' : 'is-unavailable'}`} role="status">
      <strong>Ollama {ollamaInfo.connected ? 'connected' : 'unavailable'}</strong>
      <span>Embedding {ollamaInfo.embedding_model} ({ollamaInfo.embedding_dimensions}d) · Answer {ollamaInfo.answer_model}</span>
      {ollamaInfo.connected && <small>Embedding model {ollamaInfo.model_available ? 'available' : 'missing'} · Answer model {ollamaInfo.answer_model_available ? 'available' : 'missing'}</small>}
      {ollamaInfo.message && <small>{ollamaInfo.message}</small>}
    </aside>}
    {loading && !processing ? <div className="project-state"><span className="loading-spinner" /> Loading processing status…</div> : <>
      {processing?.status === 'processing' && <p className="processing-current-stage" aria-live="polite">{current?.label || 'Preparing repository'}…</p>}
      <ol className="repository-processing-stepper">
        {STAGES.map((item) => {
          const stage = stages[item.id] || { status: item.id === 'metadata' && processing ? 'completed' : 'waiting' };
          const metric = stageMetric(stage);
          return <li className={`repository-processing-step status-${stage.status}`} key={item.id}>
            <StageIcon status={stage.status} />
            <div className="repository-processing-step-copy">
              <div><strong>{item.label}</strong><span>{stage.status === 'in_progress' ? 'In progress' : stage.status === 'completed' ? 'Completed' : stage.status === 'failed' ? 'Failed' : 'Waiting'}</span></div>
              {stage.status === 'in_progress' && stage.progress != null && <progress max="100" value={stage.progress} aria-label={`${item.label} progress`} />}
              {stage.status === 'in_progress' && stage.message && <p className="knowledge-provider-note">{stage.message}</p>}
              {metric && <small>{metric}</small>}
              {stage.error_message && <p className="repository-analysis-error">{stage.error_message}</p>}
            </div>
          </li>;
        })}
      </ol>
      {processing?.status === 'failed' && <div className="processing-failure" role="alert">
        <strong>{STAGES.find((stage) => stage.id === processing.failure_stage)?.label || 'Processing failed'}</strong>
        <p>{processing.error_message || stages[processing.failure_stage]?.error_message || 'This stage failed.'}</p>
        <button className="secondary-button" type="button" disabled={retrying} onClick={retryFailedStage}>{retrying ? 'Retrying…' : 'Retry failed stage'}</button>
      </div>}
      {processing?.status === 'ready' && processing.ready_for_questions && <section className="repository-ask-panel">
        <div><strong>Ask about this repository</strong><span>Searches completed, commit-scoped source and functional evidence.</span></div>
        <form onSubmit={askQuestion}>
          <label htmlFor={`repository-question-${repository.id}`}>Your question</label>
          <div><input id={`repository-question-${repository.id}`} value={question} onChange={(event) => setQuestion(event.target.value)} maxLength={2000} placeholder="How does this application handle user sign-in?" />
            <button className="primary-button" type="submit" disabled={asking || !question.trim()}><Search size={14} />{asking ? 'Searching…' : 'Ask'}</button></div>
        </form>
        {answerEvidence && <section className="processing-evidence-results" aria-live="polite">
          <p className="repository-generated-answer">{answerEvidence.answer}</p>
          {!!answerEvidence.results?.length && <details className="answer-evidence-details">
            <summary>View supporting evidence</summary>
            <div className="answer-evidence-sources">{answerEvidence.results.map((item) => <article key={item.id}>
              <code>{item.file_path || 'Functional evidence'}{item.start_line ? `:${item.start_line}${item.end_line > item.start_line ? `-${item.end_line}` : ''}` : ''}</code>
              {item.entity_name && <strong>{item.entity_name}</strong>}<pre>{item.original_content}</pre>
            </article>)}</div>
          </details>}
        </section>}
      </section>}
    </>}
  </section>;
}
