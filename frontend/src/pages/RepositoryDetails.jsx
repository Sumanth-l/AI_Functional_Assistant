import { useEffect, useMemo, useState } from 'react';
import { ArrowLeft, ArrowUpRight, Download, ExternalLink, FolderGit2 } from 'lucide-react';
import { Link, useParams } from 'react-router-dom';
import WorkspaceShell from '../components/WorkspaceShell.jsx';
import { getGitHubBranches, getGitHubRepository, importGitHubRepository } from '../services/githubService.js';
import { getProjects } from '../services/projectService.js';

function messageFor(error) {
  return error.response?.data?.message || error.userMessage || 'GitHub could not complete this request.';
}

export default function RepositoryDetails() {
  const { owner, repo } = useParams();
  const [repository, setRepository] = useState(null);
  const [branches, setBranches] = useState([]);
  const [branchPage, setBranchPage] = useState(1);
  const [hasMoreBranches, setHasMoreBranches] = useState(false);
  const [projects, setProjects] = useState([]);
  const [projectId, setProjectId] = useState('');
  const [branch, setBranch] = useState('');
  const [loading, setLoading] = useState(true);
  const [loadingMoreBranches, setLoadingMoreBranches] = useState(false);
  const [importing, setImporting] = useState(false);
  const [importResult, setImportResult] = useState(null);
  const [error, setError] = useState('');

  useEffect(() => {
    let active = true;
    Promise.all([getGitHubRepository(owner, repo), getGitHubBranches(owner, repo, 1, 100), getProjects()]).then(([repoInfo, branchData, projectList]) => {
      if (!active) return;
      setRepository(repoInfo);
      setBranches(branchData.branches);
      setBranchPage(branchData.page);
      setHasMoreBranches(branchData.has_next);
      setBranch(repoInfo.default_branch || branchData.branches[0]?.name || '');
      setProjects(projectList.filter((project) => project.user_role === 'admin'));
    }).catch((requestError) => {
      if (active) setError(messageFor(requestError));
    }).finally(() => {
      if (active) setLoading(false);
    });
    return () => { active = false; };
  }, [owner, repo]);

  const importForProject = useMemo(() => projects.find((project) => String(project.id) === String(projectId))?.repository_import, [projects, projectId]);

  async function loadMoreBranches() {
    setLoadingMoreBranches(true);
    setError('');
    try {
      const result = await getGitHubBranches(owner, repo, branchPage + 1, 100);
      setBranches((current) => [...current, ...result.branches]);
      setBranchPage(result.page);
      setHasMoreBranches(result.has_next);
    } catch (requestError) {
      setError(messageFor(requestError));
    } finally {
      setLoadingMoreBranches(false);
    }
  }

  async function handleImport(event) {
    event.preventDefault();
    setError('');
    setImportResult(null);
    if (!projectId) return setError('Select a project you administer.');
    if (!branch) return setError('Select a branch to import.');
    setImporting(true);
    try {
      const result = await importGitHubRepository({ project_id: Number(projectId), owner, repository: repo, branch });
      setImportResult(result);
      setProjects((current) => current.map((project) => project.id === Number(projectId) ? { ...project, repository_import: result } : project));
    } catch (requestError) {
      setError(messageFor(requestError));
    } finally {
      setImporting(false);
    }
  }

  return (
    <WorkspaceShell activeNav="GitHub" breadcrumb={repository?.name || repo}>
      <div className="page-content github-page">
        <Link className="back-link" to="/integrations/github"><ArrowLeft size={15} /> Repositories</Link>
        {error && <div className="project-alert" role="alert">{error}</div>}
        {loading ? <div className="project-state"><span className="loading-spinner" /> Loading repository details…</div> : repository && <>
          <section className="github-detail-card panel"><span className="github-detail-icon"><FolderGit2 size={23} /></span><div className="github-detail-main"><div className="eyebrow">{repository.owner}</div><h1>{repository.name}</h1><p>{repository.description || 'No repository description provided.'}</p><div className="github-detail-meta"><span className={`visibility-badge visibility-${repository.visibility}`}>{repository.visibility}</span><span>{repository.language || 'Language not specified'}</span><span>Default branch: <strong>{repository.default_branch}</strong></span><span>Updated {repository.updated_at ? new Date(repository.updated_at).toLocaleString() : '—'}</span></div></div><a className="secondary-button" href={repository.html_url} target="_blank" rel="noreferrer">Open GitHub <ArrowUpRight size={13} /></a></section>
          {importForProject && <div className="project-success" role="status">This repository is already associated with <Link to={`/projects/${projectId}`}>{projects.find((project) => String(project.id) === String(projectId))?.name}</Link>. Status: {importForProject.import_status}.</div>}
          {importResult && <div className="project-success" role="status">Import complete: {importResult.file_count} source files stored ({(importResult.total_bytes / 1024).toFixed(1)} KB). <Link to={`/projects/${projectId}`}>View project</Link></div>}
          <section className="github-import-panel panel"><div className="panel-kicker">IMPORT TO A PROJECT</div><h2>Select a branch and project</h2><p>Source files are stored with their paths in your database. Binary files and common dependency/build folders are skipped.</p>{projects.length === 0 ? <div className="github-no-project">You need to administer a project before importing. <Link to="/projects/new">Create a project</Link></div> : <form className="github-import-form" onSubmit={handleImport}><label htmlFor="github-project">Internal project</label><select id="github-project" value={projectId} onChange={(event) => { setProjectId(event.target.value); setImportResult(null); }} required><option value="">Select a project</option>{projects.map((project) => <option key={project.id} value={project.id}>{project.name}</option>)}</select><label htmlFor="github-branch">Branch to import</label><div className="branch-select-row"><select id="github-branch" value={branch} onChange={(event) => { setBranch(event.target.value); setImportResult(null); }} required>{branches.map((item) => <option key={item.name} value={item.name}>{item.name}</option>)}</select>{hasMoreBranches && <button className="secondary-button" type="button" onClick={loadMoreBranches} disabled={loadingMoreBranches}>{loadingMoreBranches ? 'Loading…' : 'Load branches'}</button>}</div><button className="primary-button" type="submit" disabled={importing || !branch || !projectId}><Download size={15} />{importing ? 'Importing repository…' : 'Import repository'}</button>{importing && <div className="import-progress" role="status"><span className="loading-spinner" /> Fetching branch archive, filtering source files, and storing them…</div>}</form>}</section>
        </>}
      </div>
    </WorkspaceShell>
  );
}
