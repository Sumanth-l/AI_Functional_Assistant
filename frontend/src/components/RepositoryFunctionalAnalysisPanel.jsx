import { useCallback, useEffect, useState } from 'react';
import { AlertCircle, BookOpenCheck, GitBranch, RefreshCw, ShieldCheck, Workflow } from 'lucide-react';
import {
  getRepositoryBusinessRules,
  getRepositoryFeatures,
  getRepositoryFile,
  getRepositoryFiles,
  getRepositoryFunctionalAnalysis,
  getRepositoryRoles,
  getRepositoryWorkflows,
  startRepositoryFunctionalAnalysis,
} from '../services/githubService.js';

const ACTIVE = new Set(['queued', 'processing']);

function messageFrom(error) {
  return error.response?.data?.message || error.userMessage || 'Functional analysis could not be loaded.';
}

function EvidenceButtons({ evidence = [], onOpen }) {
  if (!evidence.length) return <span className="functional-no-evidence">No source references recorded.</span>;
  return <div className="functional-evidence-list">{evidence.map((item, index) => <button type="button" key={`${item.file_path}-${item.line_start}-${index}`} onClick={() => onOpen(item)} title={item.description || item.file_path}>
    <code>{item.file_path}:{item.line_start}{item.line_end > item.line_start ? `–${item.line_end}` : ''}</code>
  </button>)}</div>;
}

export default function RepositoryFunctionalAnalysisPanel({ repository, technicalAnalysis }) {
  const [analysis, setAnalysis] = useState(null);
  const [features, setFeatures] = useState([]);
  const [rules, setRules] = useState([]);
  const [workflows, setWorkflows] = useState([]);
  const [roles, setRoles] = useState({ roles: [], role_summary: {} });
  const [selectedFeature, setSelectedFeature] = useState(null);
  const [selectedWorkflow, setSelectedWorkflow] = useState(null);
  const [source, setSource] = useState(null);
  const [sourceBusy, setSourceBusy] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const refresh = useCallback(async () => {
    try {
      const current = await getRepositoryFunctionalAnalysis(repository.id, technicalAnalysis?.commit_sha);
      setAnalysis(current);
      if (current?.status === 'completed') {
        const [featureRows, ruleRows, workflowRows, roleData] = await Promise.all([
          getRepositoryFeatures(repository.id, current.commit_sha),
          getRepositoryBusinessRules(repository.id, current.commit_sha),
          getRepositoryWorkflows(repository.id, current.commit_sha),
          getRepositoryRoles(repository.id, current.commit_sha),
        ]);
        setFeatures(featureRows || []);
        setRules(ruleRows || []);
        setWorkflows(workflowRows || []);
        setRoles(roleData || { roles: [], role_summary: {} });
      }
      setError('');
    } catch (requestError) {
      setError(messageFrom(requestError));
    }
  }, [repository.id, technicalAnalysis?.commit_sha]);

  useEffect(() => { refresh(); }, [refresh]);
  useEffect(() => {
    if (!ACTIVE.has(analysis?.status)) return undefined;
    const timer = window.setInterval(refresh, 1500);
    return () => window.clearInterval(timer);
  }, [analysis?.status, refresh]);

  async function runAnalysis() {
    setBusy(true);
    setError('');
    try {
      const result = await startRepositoryFunctionalAnalysis(repository.id, analysis?.status === 'completed');
      setAnalysis(result.analysis);
      if (result.analysis?.status === 'completed') await refresh();
    } catch (requestError) {
      setError(messageFrom(requestError));
    } finally {
      setBusy(false);
    }
  }

  async function openEvidence(item) {
    setSourceBusy(true);
    setError('');
    try {
      const listing = await getRepositoryFiles(repository.id, 1, 100, item.file_path);
      const file = listing.files?.find((candidate) => candidate.file_path === item.file_path);
      if (!file) throw new Error(`The stored file ${item.file_path} was not found for this commit.`);
      const detail = await getRepositoryFile(repository.id, file.id);
      const sourceLines = (detail.file_content || '').split(/\r?\n/);
      const first = Math.max(1, item.line_start - 3);
      const last = Math.min(sourceLines.length, Math.max(item.line_end, item.line_start) + 3, first + 59);
      setSource({ path: item.file_path, evidence: item, first, lines: sourceLines.slice(first - 1, last) });
    } catch (requestError) {
      setError(requestError.message || messageFrom(requestError));
    } finally {
      setSourceBusy(false);
    }
  }

  const canRun = technicalAnalysis?.status === 'completed' && technicalAnalysis.commit_sha;
  const moduleNames = Object.fromEntries((analysis?.overview?.modules || []).map((item) => [item.id, item.name]));
  const currentRoleSummary = roles.role_summary || analysis?.role_summary || {};

  return <section className="functional-analysis-panel" aria-label={`Functional analysis for ${repository.full_name}`}>
    <div className="functional-analysis-header">
      <div><strong>Functional overview</strong><span>Evidence-based summary of implemented screens, APIs, rules, and workflows.</span></div>
      <button className="secondary-button" type="button" onClick={runAnalysis} disabled={!canRun || busy || ACTIVE.has(analysis?.status)}>
        <RefreshCw size={14} className={ACTIVE.has(analysis?.status) ? 'spin' : ''} />
        {ACTIVE.has(analysis?.status) ? 'Analyzing…' : analysis?.status === 'completed' ? 'Reanalyze' : analysis?.status === 'failed' ? 'Retry analysis' : 'Analyze functionality'}
      </button>
    </div>
    {!canRun && <p className="functional-analysis-hint">Complete technical analysis for the ingested commit first.</p>}
    {error && <div className="repository-ingestion-error" role="alert"><AlertCircle size={14} />{error}</div>}
    {analysis && <>
      <div className="functional-analysis-status" aria-live="polite">
        <span>{analysis.stage === 'completed' ? 'Functional analysis complete' : (analysis.stage || analysis.status)}</span>
        <code title={analysis.commit_sha}>{analysis.commit_sha?.slice(0, 12)} · version {analysis.version}</code>
        {ACTIVE.has(analysis.status) && <strong>{analysis.progress || 0}%</strong>}
      </div>
      {ACTIVE.has(analysis.status) && <progress max="100" value={analysis.progress || 0} aria-label="Functional analysis progress" />}
      {analysis.status === 'failed' && <p className="repository-analysis-error">{analysis.error_message}</p>}
      {analysis.status === 'completed' && <>
        <div className="functional-analysis-summary">
          <span><strong>{analysis.feature_count}</strong> features</span><span><strong>{analysis.rule_count}</strong> rules</span>
          <span><strong>{analysis.workflow_count}</strong> workflows</span><span><strong>{analysis.relationship_count}</strong> module links</span>
          <span><strong>{roles.roles?.length || 0}</strong> explicit roles</span>
        </div>
        <section className="functional-overview-card">
          <div className="functional-section-title"><BookOpenCheck size={15} /><strong>Application purpose</strong></div>
          <p>{analysis.application_purpose}</p>
          <div className="functional-overview-meta"><span>Domain: <strong>{analysis.business_domain || 'Not identified'}</strong></span><span>Evidence: <strong>{analysis.overview?.purpose_evidence_status?.replaceAll('_', ' ')}</strong></span></div>
          <EvidenceButtons evidence={analysis.overview?.purpose_evidence || []} onOpen={openEvidence} />
        </section>

        <div className="functional-analysis-grid">
          <section className="functional-data-card"><h4>Features</h4>
            {features.map((feature) => <button key={feature.id} className={`functional-select-row ${selectedFeature?.id === feature.id ? 'selected' : ''}`} type="button" onClick={() => { setSelectedFeature(feature); setSelectedWorkflow(null); }}>
              <span><strong>{feature.name}</strong><small>{feature.evidence_status.replaceAll('_', ' ')}</small></span><small>{feature.api_endpoints.length} APIs</small>
            </button>)}
            {selectedFeature && <div className="functional-detail-card"><h5>{selectedFeature.name}</h5><p>{selectedFeature.description}</p>
              <p><strong>Actions:</strong> {selectedFeature.user_actions.join(' · ')}</p>
              <p><strong>Frontend screens/components:</strong> {selectedFeature.frontend_components.map((item) => item.name).join(', ') || 'None identified'}</p>
              <p><strong>API endpoints:</strong> {selectedFeature.api_endpoints.map((item) => `${item.method} ${item.path}`).join(', ') || 'None identified'}</p>
              <p><strong>Backend handlers:</strong> {selectedFeature.backend_services.map((item) => item.file_path).join(', ') || 'None identified'}</p>
              <p><strong>Models:</strong> {selectedFeature.database_models.map((item) => item.name).join(', ') || 'None identified'}</p>
              <p><strong>Validations:</strong> {selectedFeature.validations.join(', ') || 'No linked validations identified'}</p>
              <EvidenceButtons evidence={selectedFeature.evidence} onOpen={openEvidence} />
            </div>}
          </section>
          <section className="functional-data-card"><h4><ShieldCheck size={14} /> Roles and access</h4>
            {roles.roles?.length ? roles.roles.map((role) => <div className="functional-role" key={role.id}><strong>{role.role_name}</strong><p>{role.description}</p><span>Permissions: {role.permissions.join(', ') || 'No operation mapping extracted'}</span><EvidenceButtons evidence={role.evidence} onOpen={openEvidence} /></div>) : <div className="functional-role-finding"><p>{currentRoleSummary.role_finding?.description || 'No explicit user roles were identified.'}</p><small>Status: {currentRoleSummary.role_finding?.evidence_status?.replaceAll('_', ' ') || 'possible interpretation'}</small></div>}
            <p className="functional-role-finding">{currentRoleSummary.authentication_finding?.description}</p>
            {currentRoleSummary.authentication_mechanisms?.map((mechanism) => <div key={mechanism.name}><strong>{mechanism.name}</strong><EvidenceButtons evidence={mechanism.evidence} onOpen={openEvidence} /></div>)}
          </section>
        </div>

        <div className="functional-analysis-grid">
          <section className="functional-data-card"><h4>Business rules and validations</h4>
            {rules.length ? rules.map((rule) => <details key={rule.id} className="functional-rule"><summary>{rule.name}<small>{rule.evidence_status.replaceAll('_', ' ')}</small></summary><p>{rule.description}</p><EvidenceButtons evidence={rule.evidence} onOpen={openEvidence} /></details>) : <p>No explicit business rules were extracted.</p>}
          </section>
          <section className="functional-data-card"><h4><Workflow size={14} /> Workflows</h4>
            {workflows.map((workflow) => <button type="button" key={workflow.id} className={`functional-select-row ${selectedWorkflow?.id === workflow.id ? 'selected' : ''}`} onClick={() => { setSelectedWorkflow(workflow); setSelectedFeature(null); }}><span><strong>{workflow.name}</strong><small>{workflow.trigger}</small></span><small>{workflow.steps.length} steps</small></button>)}
            {selectedWorkflow && <div className="functional-detail-card"><h5>{selectedWorkflow.name}</h5><p>{selectedWorkflow.description}</p><ol>{selectedWorkflow.steps.map((step) => <li key={step.id}><strong>{step.actor_action}</strong><p>{step.system_action}</p>{step.api_endpoint && <code>{step.api_endpoint}</code>}<EvidenceButtons evidence={step.evidence} onOpen={openEvidence} /></li>)}</ol></div>}
          </section>
        </div>

        <section className="functional-data-card functional-wide-card"><h4>Database models and relationships</h4>
          {(analysis.overview?.database_models || []).length ? analysis.overview.database_models.map((model) => <details className="functional-model" key={model.name}><summary>{model.name}<small>Used by: {model.features.join(', ') || 'No feature link identified'}</small></summary>
            {model.fields.map((field) => <div key={field.name} className="functional-model-field"><strong>{field.name}</strong><span>{field.type || 'type not extracted'}{field.required ? ' · required' : ''}{field.unique ? ' · unique' : ''}{field.reference ? ` · references ${field.reference}` : ''}{field.allowed_values?.length ? ` · allowed: ${field.allowed_values.join(', ')}` : ''}{field.default ? ` · default: ${field.default}` : ''}</span><EvidenceButtons evidence={field.evidence} onOpen={openEvidence} /></div>)}
            <EvidenceButtons evidence={model.evidence} onOpen={openEvidence} />
          </details>) : <p>No database model declarations were extracted.</p>}
          <h5>Module relationships</h5>
          {(analysis.overview?.module_interactions || []).length ? analysis.overview.module_interactions.map((item, index) => <div className="functional-module-link" key={`${item.source_module_id}-${item.target_module_id}-${item.relationship_type}-${index}`}>
            <span>{moduleNames[item.source_module_id] || `Module ${item.source_module_id}`} → {moduleNames[item.target_module_id] || `Module ${item.target_module_id}`}</span><small>{item.relationship_type.replaceAll('_', ' ')}</small><EvidenceButtons evidence={item.evidence} onOpen={openEvidence} />
          </div>) : <p>No cross-module links were confirmed in imports, router mounts, or frontend API calls.</p>}
        </section>
      </>}
    </>}
    {sourceBusy && <div className="functional-source-modal"><span className="loading-spinner" /> Loading source evidence…</div>}
    {source && <div className="functional-source-backdrop" role="presentation" onClick={() => setSource(null)}><section className="functional-source-modal" role="dialog" aria-modal="true" aria-label={`Source evidence ${source.path}`} onClick={(event) => event.stopPropagation()}>
      <header><strong>{source.path}:{source.evidence.line_start}{source.evidence.line_end > source.evidence.line_start ? `–${source.evidence.line_end}` : ''}</strong><button type="button" onClick={() => setSource(null)}>Close</button></header>
      {source.evidence.description && <p>{source.evidence.description}</p>}
      <pre>{source.lines.map((line, index) => <code className={source.first + index >= source.evidence.line_start && source.first + index <= source.evidence.line_end ? 'highlight' : ''} key={source.first + index}><span>{source.first + index}</span>{line || ' '}{'\n'}</code>)}</pre>
    </section></div>}
  </section>;
}
