import { useEffect, useMemo, useState } from 'react';
import { ArrowUpRight, FolderKanban, Plus, Search } from 'lucide-react';
import { Link, useLocation } from 'react-router-dom';
import WorkspaceShell from '../components/WorkspaceShell.jsx';
import { getProjects } from '../services/projectService.js';
import '../project.css';

function requestMessage(error) {
  return error.response?.data?.message || error.userMessage || 'Could not load your projects. Please try again.';
}

export default function Projects() {
  const location = useLocation();
  const [projects, setProjects] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [query, setQuery] = useState('');
  const [notice, setNotice] = useState(location.state?.notice || '');

  useEffect(() => {
    let active = true;
    getProjects().then((items) => {
      if (active) setProjects(items);
    }).catch((requestError) => {
      if (active) setError(requestMessage(requestError));
    }).finally(() => {
      if (active) setLoading(false);
    });
    return () => { active = false; };
  }, []);

  const filteredProjects = useMemo(() => {
    const needle = query.trim().toLowerCase();
    if (!needle) return projects;
    return projects.filter((project) => `${project.name} ${project.description || ''}`.toLowerCase().includes(needle));
  }, [projects, query]);

  return (
    <WorkspaceShell activeNav="Projects" breadcrumb="Projects">
      <div className="page-content project-page">
        <section className="welcome-row">
          <div><div className="eyebrow">WORKSPACE</div><h1>Projects</h1><p>Manage the projects you and your team can access.</p></div>
          <Link className="primary-button" to="/projects/new"><Plus size={16} /> Create project</Link>
        </section>
        {notice && <div className="project-success" role="status">{notice}<button className="notice-dismiss" type="button" aria-label="Dismiss message" onClick={() => setNotice('')}>×</button></div>}
        <div className="project-toolbar">
          <div className="project-search"><Search size={16} /><input aria-label="Search projects" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Search projects" /></div>
          <span className="project-count">{projects.length} {projects.length === 1 ? 'project' : 'projects'}</span>
        </div>
        {error && <div className="project-alert" role="alert">{error} <button onClick={() => window.location.reload()}>Retry</button></div>}
        {loading ? <div className="project-state"><span className="loading-spinner" /> Loading projects…</div> : filteredProjects.length ? (
          <div className="project-grid">
            {filteredProjects.map((project) => (
              <article className="project-card" key={project.id}>
                <div className="project-card-top"><span className="project-card-icon"><FolderKanban size={19} /></span><span className={`role-chip role-${project.user_role}`}>{project.user_role}</span></div>
                <Link to={`/projects/${project.id}`} className="project-card-title">{project.name}<ArrowUpRight size={15} /></Link>
                <p>{project.description || 'No description provided.'}</p>
                {project.repository_url && <a className="repo-link" href={project.repository_url} target="_blank" rel="noreferrer">{project.repository_url}<ArrowUpRight size={12} /></a>}
                <div className="project-card-footer"><span>{project.member_count} {project.member_count === 1 ? 'member' : 'members'}</span><span>Updated {new Date(project.updated_at).toLocaleDateString()}</span></div>
              </article>
            ))}
          </div>
        ) : projects.length === 0 && !error ? (
          <div className="project-empty"><span className="project-empty-icon"><FolderKanban size={23} /></span><h2>No projects yet</h2><p>Create a project to keep its details and team members together.</p><Link className="primary-button" to="/projects/new"><Plus size={16} /> Create your first project</Link></div>
        ) : !error ? <div className="project-empty compact-empty"><h2>No matching projects</h2><p>Try another name or description.</p></div> : null}
      </div>
    </WorkspaceShell>
  );
}
