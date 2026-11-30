import { useCallback, useEffect, useState } from 'react';
import { UserPlus, Users, X } from 'lucide-react';
import { addProjectMember, getProjectMembers, removeProjectMember } from '../services/projectService.js';

export default function ProjectMembers({ projectId, userRole }) {
  const [members, setMembers] = useState([]);
  const [email, setEmail] = useState('');
  const [role, setRole] = useState('member');
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  const refresh = useCallback(async () => {
    setError('');
    try {
      setMembers(await getProjectMembers(projectId));
    } catch (requestError) {
      setError(requestError.response?.data?.message || requestError.userMessage || 'Could not load project members.');
    } finally {
      setLoading(false);
    }
  }, [projectId]);

  useEffect(() => { refresh(); }, [refresh]);

  async function handleAdd(event) {
    event.preventDefault();
    setError('');
    setNotice('');
    if (!email.trim() || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.trim())) return setError('Enter a valid email address.');
    setBusy(true);
    try {
      const member = await addProjectMember(projectId, { email: email.trim(), role });
      setEmail('');
      setNotice(`${member.full_name} was added as ${member.role}.`);
      await refresh();
    } catch (requestError) {
      setError(requestError.response?.data?.message || requestError.userMessage || 'Could not add this member.');
    } finally {
      setBusy(false);
    }
  }

  async function handleRemove(member) {
    if (!window.confirm(`Remove ${member.full_name} from this project?`)) return;
    setError('');
    setNotice('');
    try {
      await removeProjectMember(projectId, member.id);
      setNotice(`${member.full_name} was removed from the project.`);
      await refresh();
    } catch (requestError) {
      setError(requestError.response?.data?.message || requestError.userMessage || 'Could not remove this member.');
    }
  }

  return (
    <section className="panel members-panel">
      <div className="panel-heading"><div><div className="panel-kicker">PROJECT ACCESS</div><h2>Members</h2></div><span className="member-count"><Users size={14} /> {members.length}</span></div>
      {error && <div className="project-alert" role="alert">{error}</div>}
      {notice && <div className="project-success compact-success" role="status">{notice}</div>}
      {userRole === 'admin' && <form className="member-invite-form" onSubmit={handleAdd}><input type="email" aria-label="Member email" placeholder="Add an existing user by email" value={email} onChange={(event) => setEmail(event.target.value)} /><select aria-label="Project role" value={role} onChange={(event) => setRole(event.target.value)}><option value="member">Member</option><option value="admin">Admin</option></select><button className="primary-button" type="submit" disabled={busy}><UserPlus size={15} />{busy ? 'Adding…' : 'Add'}</button></form>}
      {loading ? <div className="project-state"><span className="loading-spinner" /> Loading members…</div> : members.length ? (
        <div className="member-list">{members.map((member) => <div className="member-row" key={member.id}><span className="member-avatar">{member.full_name.split(/\s+/).map((part) => part[0]).join('').slice(0, 2).toUpperCase()}</span><span className="member-identity"><strong>{member.full_name}</strong><small>{member.email}</small></span><span className={`role-chip role-${member.role}`}>{member.role}</span>{userRole === 'admin' && <button className="remove-member" type="button" aria-label={`Remove ${member.full_name}`} onClick={() => handleRemove(member)}><X size={15} /></button>}</div>)}</div>
      ) : <div className="member-empty">No members found.</div>}
    </section>
  );
}
