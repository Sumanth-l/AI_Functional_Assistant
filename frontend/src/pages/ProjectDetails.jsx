import { useEffect, useState } from 'react';
import { ArrowLeft, Check, ExternalLink, FolderKanban, Pencil, Trash2 } from 'lucide-react';
import { Link, useLocation, useNavigate, useParams } from 'react-router-dom';
import ProjectMembers from '../components/ProjectMembers.jsx';
import WorkspaceShell from '../components/WorkspaceShell.jsx';
import { deleteProject, getProjectById, updateProject } from '../services/projectService.js';
import '../github.css';

export default function ProjectDetails() {
  const { projectId } = useParams();
  const location = useLocation();
  const navigate = useNavigate();
  const [project, setProject] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState(location.state?.notice || '');
  const [editing, setEditing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [repositoryUrl, setRepositoryUrl] = useState('');

  useEffect(() => {
    let active = true;
    getProjectById(projectId).then((item) => {
      if (!active) return;
      setProject(item);
      setName(item.name);
      setDescription(item.description || '');
      setRepositoryUrl(item.repository_url || '');
    }).catch((requestError) => {
      if (active) setError(requestError.response?.data?.message || requestError.userMessage || 'Could not load this project.');
    }).finally(() => {
      if (active) setLoading(false);
    });
    return () => { active = false; };
  }, [projectId]);

  async function handleUpdate(event) {
    event.preventDefault();
    setError('');
    if (!name.trim()) return setError('Project name is required.');
    if (repositoryUrl.trim()) {
      try {
        const url = new URL(repositoryUrl.trim());
        if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password) throw new Error();
      } catch {
        return setError('Enter a valid HTTP or HTTPS repository URL without embedded credentials.');
      }
    }
    setBusy(true);
    try {
      const updated = await updateProject(projectId, { name: name.trim(), description: description.trim(), repository_url: repositoryUrl.trim() || null });
      setProject(updated);
      setNotice('Project details saved.');
      setEditing(false);
    } catch (requestError) {
      setError(requestError.response?.data?.message || requestError.userMessage || 'Could not save project changes.');
    } finally {
      setBusy(false);
    }
  }

  async function handleDelete() {
    if (!window.confirm(`Delete “${project.name}” and its project memberships? This cannot be undone.`)) return;
    setError('');
    setBusy(true);
    try {
      await deleteProject(projectId);
      navigate('/projects', { replace: true });
    } catch (requestError) {
      setError(requestError.response?.data?.message || requestError.userMessage || 'Could not delete this project.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <WorkspaceShell activeNav="Projects" breadcrumb={project?.name || 'Project details'}>
      <div className="page-content project-page">
        <Link className="back-link" to="/projects"><ArrowLeft size={15} /> All projects</Link>
        {error && <div className="project-alert" role="alert">{error}</div>}
        {loading ? <div className="project-state"><span className="loading-spinner" /> Loading project…</div> : project && <>
          {notice && <div className="project-success" role="status"><Check size={17} />{notice}</div>}
          <section className="project-detail-header panel">
            <div className="project-detail-icon"><span className="project-card-icon"><FolderKanban size={20} /></span></div>
            <div className="project-detail-title"><div className="eyebrow">PROJECT DETAILS</div><h1>{project.name}</h1><p>{project.description || 'No description provided.'}</p><div className="project-detail-meta"><span className={`role-chip role-${project.user_role}`}>{project.user_role}</span><span>{project.member_count} {project.member_count === 1 ? 'member' : 'members'}</span>{project.repository_url && <a href={project.repository_url} target="_blank" rel="noreferrer">Repository <ExternalLink size={13} /></a>}</div></div>
            {project.user_role === 'admin' && <div className="project-admin-actions"><button className="secondary-button" type="button" onClick={() => { setEditing((value) => !value); setError(''); }}><Pencil size={14} />{editing ? 'Cancel edit' : 'Edit project'}</button><button className="danger-button" type="button" onClick={handleDelete} disabled={busy}><Trash2 size={14} /> Delete</button></div>}
          </section>
          <section className="linked-repository panel">
            <div className="linked-repository-heading"><div><div className="panel-kicker">GITHUB REPOSITORY</div><h2>Repository connection</h2></div>{project.user_role === 'admin' && <Link className="secondary-button" to="/integrations/github">{project.repository_url ? 'Change repository' : 'Connect repository'}</Link>}</div>
            {project.repository_import ? <div className="linked-repository-summary"><div><a href={project.repository_import.repository_url} target="_blank" rel="noreferrer">{project.repository_import.full_name || `${project.repository_import.owner}/${project.repository_import.repository_name}`} <ExternalLink size={13} /></a><span className={`visibility-badge visibility-${project.repository_import.visibility}`}>{project.repository_import.visibility}</span></div>{project.repository_import.description && <p>{project.repository_import.description}</p>}<p>Default branch: <strong>{project.repository_import.default_branch}</strong> · Latest commit: <code>{project.repository_import.latest_commit_sha}</code></p><p>Repository ID: <strong>{project.repository_import.repository_id}</strong> · Connection status: <strong>{project.repository_import.repository_status}</strong></p></div> : project.repository_url ? <div className="linked-repository-summary"><div><a href={project.repository_url} target="_blank" rel="noreferrer">{project.repository_url.replace(/^https:\/\/github\.com\//i, '').replace(/\.git$/i, '')} <ExternalLink size={13} /></a><span className="status-pill status-connected">URL saved</span></div><p>This project has a GitHub URL without stored validation metadata. Use <Link to="/integrations/github">GitHub integration</Link> to validate it.</p></div> : <p className="linked-repository-empty">No GitHub repository is connected to this project.</p>}
          </section>
          {editing && project.user_role === 'admin' && <form className="panel project-edit-form" onSubmit={handleUpdate}><label htmlFor="edit-project-name">Project name</label><input id="edit-project-name" maxLength={160} value={name} onChange={(event) => setName(event.target.value)} required /><label htmlFor="edit-project-description">Description</label><textarea id="edit-project-description" rows={4} maxLength={10000} value={description} onChange={(event) => setDescription(event.target.value)} /><label htmlFor="edit-repository-url">Repository URL</label><input id="edit-repository-url" value={repositoryUrl} onChange={(event) => setRepositoryUrl(event.target.value)} /><button className="primary-button" type="submit" disabled={busy}>{busy ? 'Saving…' : 'Save changes'}</button></form>}
          <ProjectMembers projectId={projectId} userRole={project.user_role} />
        </>}
      </div>
    </WorkspaceShell>
  );
}
