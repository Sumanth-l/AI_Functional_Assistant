import { useState } from 'react';
import { ArrowLeft, FolderPlus } from 'lucide-react';
import { Link, useNavigate } from 'react-router-dom';
import WorkspaceShell from '../components/WorkspaceShell.jsx';
import { createProject } from '../services/projectService.js';

export default function CreateProject() {
  const navigate = useNavigate();
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [repositoryUrl, setRepositoryUrl] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  async function handleSubmit(event) {
    event.preventDefault();
    setError('');
    if (!name.trim()) return setError('Enter a project name.');
    if (name.trim().length > 160) return setError('Project names can be up to 160 characters.');
    if (description.length > 10000) return setError('Description can be up to 10,000 characters.');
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
      const project = await createProject({ name: name.trim(), description: description.trim(), repository_url: repositoryUrl.trim() || null });
      navigate('/projects', { replace: true, state: { notice: `${project.name} was created. You are its administrator.` } });
    } catch (requestError) {
      setError(requestError.response?.data?.message || requestError.userMessage || 'Unable to create the project. Please try again.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <WorkspaceShell activeNav="Projects" breadcrumb="Create project">
      <div className="page-content project-page">
        <Link className="back-link" to="/projects"><ArrowLeft size={15} /> All projects</Link>
        <section className="project-form-card">
          <div className="project-form-heading"><span className="project-card-icon"><FolderPlus size={20} /></span><div><div className="eyebrow">NEW PROJECT</div><h1>Create a project</h1><p>Add basic project details. You’ll be its project administrator.</p></div></div>
          {error && <div className="project-alert" role="alert">{error}</div>}
          <form className="project-form" onSubmit={handleSubmit}>
            <label htmlFor="project-name">Project name <span>Required</span></label>
            <input id="project-name" maxLength={160} required value={name} onChange={(event) => setName(event.target.value)} placeholder="e.g. Customer portal" />
            <label htmlFor="project-description">Description <span>Optional</span></label>
            <textarea id="project-description" rows={4} maxLength={10000} value={description} onChange={(event) => setDescription(event.target.value)} placeholder="What is this project about?" />
            <label htmlFor="repository-url">Repository URL <span>Optional</span></label>
            <input id="repository-url" type="url" maxLength={2048} value={repositoryUrl} onChange={(event) => setRepositoryUrl(event.target.value)} placeholder="https://github.com/organization/repository" />
            <div className="project-form-actions"><Link className="secondary-button" to="/projects">Cancel</Link><button className="primary-button" type="submit" disabled={busy}>{busy ? 'Creating…' : 'Create project'}</button></div>
          </form>
        </section>
      </div>
    </WorkspaceShell>
  );
}
