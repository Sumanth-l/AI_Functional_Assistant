import { useCallback, useEffect, useRef, useState } from 'react';
import { AlertCircle, CheckCircle2, Circle, FileText, LoaderCircle, MessageCircle, Search, StopCircle } from 'lucide-react';
import { downloadRepositoryDocumentation, getRepositoryProcessingStatus, searchRepositoryKnowledge, startRepositoryProcessing, stopRepositoryProcessing } from '../services/githubService.js';

const STAGES = [
  { id: 'metadata', label: 'Validate repository and metadata' },
  { id: 'ingestion', label: 'Ingest source files' },
  { id: 'code_analysis', label: 'Analyze code structure' },
  { id: 'functional_analysis', label: 'Analyze application functionality' },
  { id: 'knowledge_base', label: 'Build knowledge base and embeddings' },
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

export default function RepositoryProcessingDashboard({ repository, onChooseAnother }) {
  const [processing, setProcessing] = useState(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [retrying, setRetrying] = useState(false);
  const [stopping, setStopping] = useState(false);
  const [question, setQuestion] = useState('');
  const [asking, setAsking] = useState(false);
  const [answerEvidence, setAnswerEvidence] = useState(null);
  const [documentationLoading, setDocumentationLoading] = useState(false);
  const [documentationMessage, setDocumentationMessage] = useState('');
  const [documentationError, setDocumentationError] = useState('');
  const refreshInFlight = useRef(false);

  const refresh = useCallback(async ({ startIfMissing = false } = {}) => {
    if (refreshInFlight.current) return;
    refreshInFlight.current = true;
    try {
      const response = await getRepositoryProcessingStatus(repository.id);
      setProcessing(response.processing);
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

  async function stopProcessing() {
    setStopping(true);
    setError('');
    try {
      setProcessing(await stopRepositoryProcessing(repository.id));
    } catch (requestError) {
      setError(requestError.response?.data?.message || requestError.userMessage || 'Processing could not be stopped.');
    } finally {
      setStopping(false);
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

  async function generateDocumentation() {
    setDocumentationLoading(true);
    setDocumentationMessage('');
    setDocumentationError('');
    try {
      const { blob, filename } = await downloadRepositoryDocumentation(repository.id);
      const url = window.URL.createObjectURL(blob);
      const link = window.document.createElement('a');
      link.href = url;
      link.download = filename;
      window.document.body.appendChild(link);
      link.click();
      link.remove();
      window.setTimeout(() => window.URL.revokeObjectURL(url), 1000);
      setDocumentationMessage('Project documentation downloaded. Generate it again after repository analysis is updated.');
    } catch (requestError) {
      let message = requestError.response?.data?.message;
      if (!message && requestError.response?.data instanceof Blob) {
        try {
          const errorBody = JSON.parse(await requestError.response.data.text());
          message = errorBody.message;
        } catch {
          // Keep the friendly fallback if the server returned a non-JSON error.
        }
      }
      message ||= requestError.userMessage;
      if (!requestError.response && requestError.code !== 'ECONNABORTED') {
        message = 'The documentation endpoint did not respond. Restart Flask so it loads the new PDF route, then retry.';
      }
      setDocumentationError(message || 'Project documentation could not be generated. Please try again.');
    } finally {
      setDocumentationLoading(false);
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
    {loading && !processing ? <div className="project-state"><span className="loading-spinner" /> Loading processing status…</div> : <>
      {processing?.status === 'processing' && <p className="processing-current-stage" aria-live="polite">{processing.cancellation_requested ? 'Stopping safely…' : `${current?.label || 'Preparing repository'}…`}</p>}
      {['queued', 'processing'].includes(processing?.status) && !processing?.cancellation_requested && <button className="secondary-button processing-stop-button" type="button" disabled={stopping} onClick={stopProcessing}>
        <StopCircle size={15} />{stopping ? 'Requesting stop…' : 'Stop processing'}
      </button>}
      {processing?.cancellation_requested && <p className="processing-stop-pending" role="status">Stop requested. The active stage will finish its current safe operation, preserve completed work, then stop.</p>}
      <ol className="repository-processing-stepper">
        {STAGES.map((item) => {
          const stage = stages[item.id] || { status: item.id === 'metadata' && processing ? 'completed' : 'waiting' };
          const stageStopped = processing?.stopped_by_user && item.id === processing.failure_stage;
          const metric = stageMetric(stage);
          return <li className={`repository-processing-step status-${stage.status}`} key={item.id}>
            <StageIcon status={stage.status} />
            <div className="repository-processing-step-copy">
              <div><strong>{item.label}</strong><span>{stageStopped ? 'Stopped' : stage.status === 'in_progress' ? 'In progress' : stage.status === 'completed' ? 'Completed' : stage.status === 'failed' ? 'Failed' : 'Waiting'}</span></div>
              {stage.status === 'in_progress' && stage.progress != null && <progress max="100" value={stage.progress} aria-label={`${item.label} progress`} />}
              {stage.status === 'in_progress' && stage.message && <p className="knowledge-provider-note">{stage.message}</p>}
              {metric && <small>{metric}</small>}
              {stage.error_message && <p className="repository-analysis-error">{stage.error_message}</p>}
            </div>
          </li>;
        })}
      </ol>
      {processing?.stopped_by_user && <div className="processing-stopped" role="status">
        <strong>Processing stopped</strong>
        <p>Completed stages and saved files were preserved. You can choose another repository now.</p>
        <button className="primary-button" type="button" onClick={onChooseAnother}>Choose another repository</button>
      </div>}
      {processing?.status === 'failed' && !processing?.stopped_by_user && <div className="processing-failure" role="alert">
        <strong>{STAGES.find((stage) => stage.id === processing.failure_stage)?.label || 'Processing failed'}</strong>
        <p>{processing.error_message || stages[processing.failure_stage]?.error_message || 'This stage failed.'}</p>
        <button className="secondary-button" type="button" disabled={retrying} onClick={retryFailedStage}>{retrying ? 'Retrying…' : 'Retry failed stage'}</button>
      </div>}
      {processing?.status === 'ready' && processing.ready_for_questions && <section className="repository-ask-panel">
        <div className="repository-ready-heading"><span className="repository-ready-mark"><CheckCircle2 size={17} /></span><span><strong>Repository ready</strong><small>{repository.full_name} is prepared. Ask a functional question to get started.</small></span></div>
        <div className="repository-ready-actions">
          <button className="primary-button" type="button" onClick={() => window.document.getElementById(`repository-question-${repository.id}`)?.focus()}><MessageCircle size={15} /> Ask AI</button>
          <button className="secondary-button documentation-button" type="button" onClick={generateDocumentation} disabled={documentationLoading}><FileText size={15} />{documentationLoading ? 'Generating PDF…' : 'Generate Project Documentation'}</button>
        </div>
        {documentationMessage && <p className="documentation-feedback documentation-success" role="status">{documentationMessage}</p>}
        {documentationError && <p className="documentation-feedback documentation-error" role="alert">{documentationError}</p>}
        <div className="repository-ask-title"><strong>Ask about this repository</strong><span>Answers are grounded in the analyzed repository.</span></div>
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
