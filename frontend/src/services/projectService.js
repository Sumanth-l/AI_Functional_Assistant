import api from './api.js';

export async function createProject(payload) {
  const { data } = await api.post('/projects', payload);
  return data.project;
}

export async function getProjects() {
  const { data } = await api.get('/projects');
  return data.projects;
}

export async function getProjectById(projectId) {
  const { data } = await api.get(`/projects/${projectId}`);
  return data.project;
}

export async function updateProject(projectId, payload) {
  const { data } = await api.put(`/projects/${projectId}`, payload);
  return data.project;
}

export async function deleteProject(projectId) {
  const { data } = await api.delete(`/projects/${projectId}`);
  return data;
}

export async function addProjectMember(projectId, payload) {
  const { data } = await api.post(`/projects/${projectId}/members`, payload);
  return data.member;
}

export async function getProjectMembers(projectId) {
  const { data } = await api.get(`/projects/${projectId}/members`);
  return data.members;
}

export async function removeProjectMember(projectId, userId) {
  const { data } = await api.delete(`/projects/${projectId}/members/${userId}`);
  return data;
}
