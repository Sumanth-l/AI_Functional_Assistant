from app.extensions import db
from app.models import Project, ProjectMember, User


PASSWORD = "Password123!"


def create_user(email, name="Project User"):
    user = User(full_name=name, email=email)
    user.set_password(PASSWORD)
    db.session.add(user)
    db.session.commit()
    return user


def auth_headers(client, email):
    response = client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    assert response.status_code == 200
    return {"Authorization": f"Bearer {response.json['access_token']}"}


def create_project(client, headers, name="Project Alpha", **fields):
    payload = {"name": name, **fields}
    return client.post("/api/projects", json=payload, headers=headers)


def test_create_project_persists_creator_as_admin_and_lists_it(client):
    creator = create_user("creator@example.com", "Creator User")
    headers = auth_headers(client, creator.email)
    response = create_project(client, headers, description="A project summary", repository_url="https://github.com/example/repo")
    assert response.status_code == 201
    project_data = response.json["project"]
    assert project_data["user_role"] == "admin"
    assert project_data["member_count"] == 1
    project = db.session.get(Project, project_data["id"])
    membership = ProjectMember.query.filter_by(project_id=project.id, user_id=creator.id).one()
    assert project.created_by == creator.id
    assert membership.role == "admin"
    assert client.get("/api/projects", headers=headers).json["projects"][0]["name"] == "Project Alpha"
    assert client.get(f"/api/projects/{project.id}", headers=headers).status_code == 200


def test_project_create_requires_auth_and_valid_fields(client):
    assert client.post("/api/projects", json={"name": "Unauthenticated"}).status_code == 401
    user = create_user("creator@example.com")
    headers = auth_headers(client, user.email)
    assert create_project(client, headers, "").status_code == 400
    assert create_project(client, headers, "Bad URL", repository_url="javascript:alert(1)").status_code == 400


def test_member_assignment_access_and_duplicate_protection(client):
    admin = create_user("admin@example.com", "Project Admin")
    invitee = create_user("member@example.com", "Project Member")
    admin_headers = auth_headers(client, admin.email)
    member_headers = auth_headers(client, invitee.email)
    project = create_project(client, admin_headers).json["project"]
    project_id = project["id"]

    assert client.get(f"/api/projects/{project_id}", headers=member_headers).status_code == 404
    assert client.get("/api/projects", headers=member_headers).json["projects"] == []
    assert client.post(f"/api/projects/{project_id}/members", json={"email": invitee.email}, headers=member_headers).status_code == 404

    add_response = client.post(f"/api/projects/{project_id}/members", json={"email": invitee.email, "role": "member"}, headers=admin_headers)
    assert add_response.status_code == 201
    assert add_response.json["member"]["role"] == "member"
    assert client.post(f"/api/projects/{project_id}/members", json={"email": invitee.email}, headers=admin_headers).status_code == 409
    assert client.post(f"/api/projects/{project_id}/members", json={"email": "member@example.com", "role": "owner"}, headers=admin_headers).status_code == 400
    assert client.post(f"/api/projects/{project_id}/members", json={"email": "missing@example.com"}, headers=admin_headers).status_code == 404

    member_list = client.get(f"/api/projects/{project_id}/members", headers=member_headers)
    assert member_list.status_code == 200
    assert {member["email"] for member in member_list.json["members"]} == {admin.email, invitee.email}
    assert client.get(f"/api/projects/{project_id}", headers=member_headers).json["project"]["user_role"] == "member"


def test_non_admin_cannot_update_delete_or_manage_project_members(client):
    admin = create_user("admin@example.com", "Project Admin")
    member = create_user("member@example.com", "Project Member")
    admin_headers = auth_headers(client, admin.email)
    member_headers = auth_headers(client, member.email)
    project_id = create_project(client, admin_headers).json["project"]["id"]
    client.post(f"/api/projects/{project_id}/members", json={"email": member.email}, headers=admin_headers)

    assert client.put(f"/api/projects/{project_id}", json={"name": "Changed"}, headers=member_headers).status_code == 403
    assert client.delete(f"/api/projects/{project_id}", headers=member_headers).status_code == 403
    assert client.post(f"/api/projects/{project_id}/members", json={"email": admin.email}, headers=member_headers).status_code == 403
    assert client.delete(f"/api/projects/{project_id}/members/{admin.id}", headers=member_headers).status_code == 403


def test_admin_can_update_remove_member_and_delete_project(client):
    admin = create_user("admin@example.com", "Project Admin")
    member = create_user("member@example.com", "Project Member")
    headers = auth_headers(client, admin.email)
    project_id = create_project(client, headers).json["project"]["id"]
    client.post(f"/api/projects/{project_id}/members", json={"email": member.email}, headers=headers)

    updated = client.put(f"/api/projects/{project_id}", json={"name": "Renamed", "description": "Updated"}, headers=headers)
    assert updated.status_code == 200
    assert updated.json["project"]["name"] == "Renamed"
    assert client.delete(f"/api/projects/{project_id}/members/{admin.id}", headers=headers).status_code == 409
    assert client.delete(f"/api/projects/{project_id}/members/{member.id}", headers=headers).status_code == 200
    assert client.delete(f"/api/projects/{project_id}", headers=headers).status_code == 200
    assert db.session.get(Project, project_id) is None
    assert ProjectMember.query.filter_by(project_id=project_id).count() == 0


def test_unassigned_user_cannot_discover_another_project(client):
    owner = create_user("owner@example.com", "Owner")
    outsider = create_user("outsider@example.com", "Outsider")
    owner_headers = auth_headers(client, owner.email)
    outsider_headers = auth_headers(client, outsider.email)
    project_id = create_project(client, owner_headers).json["project"]["id"]

    assert client.get(f"/api/projects/{project_id}", headers=outsider_headers).status_code == 404
    assert client.put(f"/api/projects/{project_id}", json={"name": "Guess"}, headers=outsider_headers).status_code == 404
    assert client.delete(f"/api/projects/{project_id}", headers=outsider_headers).status_code == 404
    assert client.get(f"/api/projects/{project_id}/members", headers=outsider_headers).status_code == 404
