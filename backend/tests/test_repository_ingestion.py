from app.extensions import db
from app.models import GitHubConnection, ImportedRepositoryFile, RepositoryImport, User
from app.services import repository_ingestion_service as ingestion


def make_user(client, email="ingest@example.com"):
    user = User(full_name="Ingest User", email=email)
    user.set_password("Password123!")
    db.session.add(user)
    db.session.commit()
    response = client.post("/api/auth/login", json={"email": email, "password": "Password123!"})
    return user, {"Authorization": f"Bearer {response.json['access_token']}"}


def make_repository(user):
    db.session.add(GitHubConnection(
        user_id=user.id,
        github_user_id=98765,
        github_login="octocat",
        encrypted_access_token="not-used-by-fake-client",
    ))
    repository = RepositoryImport(
        connected_by_user_id=user.id,
        github_owner="octocat",
        repository_name="sample",
        github_repository_id=54321,
        repository_url="https://github.com/octocat/sample",
        selected_branch="main",
        default_branch="main",
        latest_commit_sha="old-sha",
        visibility="public",
        import_status="connected",
    )
    db.session.add(repository)
    db.session.commit()
    return repository


def test_path_filter_excludes_secrets_generated_and_vendor_content():
    assert ingestion._path_details("src/app.tsx")["language"] == "TypeScript"
    assert ingestion._path_details("README.md")["language"] == "Markdown"
    assert ingestion._path_details("node_modules/pkg/index.js") is None
    assert ingestion._path_details(".agents/skills/guide.md") is None
    assert ingestion._path_details("backend/.claude/skills/guide.md") is None
    assert ingestion._path_details("frontend/.cursor/rules/review.mdc") is None
    assert ingestion._path_details("tools/.devin/skills/guide.md") is None
    assert ingestion._path_details("BACKEND/.AGENTS/skills/guide.md") is None
    assert ingestion._path_details("src/auth/login.ts")["language"] == "TypeScript"
    assert ingestion._path_details("services/api/prisma/schema.prisma")["language"] == "Prisma"
    assert ingestion._path_details(".env.production") is None
    assert ingestion._path_details("config/secrets.yaml") is None
    assert ingestion._path_details("src/app.generated.ts") is None
    assert ingestion._path_details("../outside.py") is None
    assert ingestion._path_details("images/logo.png") is None


def test_ingestion_fetches_supported_text_and_reuses_unchanged_blobs(app, monkeypatch):
    contents = {
        "blob-main": b"print('hello')\n",
        "blob-readme": b"# Example\n",
        "blob-binary": b"\x00\x01\x02",
        "blob-secret": b"token = 'ghp_" + (b"A" * 40) + b"'\n",
    }

    class FakeGitHubClient:
        tree_calls = 0
        fetched = []
        commit = "commit-one"

        def __init__(self, _connection):
            pass

        def branch(self, _owner, _name, branch_name):
            return {"name": branch_name, "commit_sha": self.commit}

        def tree(self, _owner, _name, _commit):
            type(self).tree_calls += 1
            values = [
                ("src/main.py", "blob-main", contents["blob-main"]),
                ("README.md", "blob-readme", contents["blob-readme"]),
                ("src/binary.py", "blob-binary", contents["blob-binary"]),
                ("config/settings.py", "blob-secret", contents["blob-secret"]),
                (".env", "ignored-env", b"secret"),
                ("node_modules/lib/index.js", "ignored-node", b"ignored"),
                ("src/app.generated.ts", "ignored-generated", b"ignored"),
                (".agents/skills/guide.md", "ignored-agents", b"tool documentation"),
                ("backend/.claude/skills/guide.md", "ignored-claude", b"tool documentation"),
                ("frontend/.cursor/rules/review.md", "ignored-cursor", b"tool documentation"),
                ("tools/.devin/skills/guide.md", "ignored-devin", b"tool documentation"),
            ]
            return {
                "truncated": False,
                "tree": [
                    {"path": path, "type": "blob", "mode": "100644", "sha": sha, "size": len(raw)}
                    for path, sha, raw in values
                ],
            }

        def blob(self, _owner, _name, sha):
            type(self).fetched.append(sha)
            return contents[sha]

    monkeypatch.setattr(ingestion, "GitHubClient", FakeGitHubClient)
    user = User(full_name="Ingest", email="service@example.com")
    user.set_password("Password123!")
    db.session.add(user)
    db.session.commit()
    repository = make_repository(user)

    ingestion._run_ingestion(app, repository.id, user.id)
    db.session.expire_all()
    repository = db.session.get(RepositoryImport, repository.id)
    files = ImportedRepositoryFile.query.filter_by(repository_import_id=repository.id).order_by(ImportedRepositoryFile.path).all()
    assert repository.ingestion_status == "completed"
    assert repository.last_imported_commit_sha == "commit-one"
    assert repository.files_discovered == 11
    assert repository.files_supported == 4
    assert repository.files_downloaded == 4
    assert repository.files_skipped == 9
    assert repository.file_count == 2
    assert [file.path for file in files] == ["README.md", "src/main.py"]
    assert not any("/.agents/" in file.path or "/.claude/" in file.path
                   or "/.cursor/" in file.path or "/.devin/" in file.path for file in files)
    assert not any(sha.startswith("ignored-") for sha in FakeGitHubClient.fetched)
    assert files[0].language == "Markdown"
    assert files[1].file_name == "main.py"
    assert files[1].branch_name == "main"
    assert files[1].commit_sha == "commit-one"

    tree_calls = FakeGitHubClient.tree_calls
    fetched_after_first_run = list(FakeGitHubClient.fetched)
    ingestion._run_ingestion(app, repository.id, user.id)
    assert FakeGitHubClient.tree_calls == tree_calls
    assert FakeGitHubClient.fetched == fetched_after_first_run

    FakeGitHubClient.commit = "commit-two"
    ingestion._run_ingestion(app, repository.id, user.id)
    db.session.expire_all()
    files = ImportedRepositoryFile.query.filter_by(repository_import_id=repository.id).all()
    assert len(files) == 2
    assert {file.commit_sha for file in files} == {"commit-two"}
    assert FakeGitHubClient.fetched.count("blob-main") == 1
    assert FakeGitHubClient.fetched.count("blob-readme") == 1


def test_ingestion_api_is_authenticated_and_starts_user_owned_repository(client, monkeypatch):
    user, headers = make_user(client)
    repository = make_repository(user)
    starts = []
    monkeypatch.setattr(
        "app.routes.github_routes.start_repository_ingestion",
        lambda app, repository_id, user_id: starts.append((repository_id, user_id)),
    )

    assert client.post(f"/api/github/repositories/{repository.id}/ingest").status_code == 401
    response = client.post(
        f"/api/github/repositories/{repository.id}/ingest",
        json={"branch_name": "main"},
        headers=headers,
    )
    assert response.status_code == 202
    assert response.json["ingestion"]["ingestion_status"] == "preparing"
    assert starts == [(repository.id, user.id)]

    status = client.get(f"/api/github/repositories/{repository.id}/ingestion-status", headers=headers)
    assert status.status_code == 200
    assert status.json["ingestion"]["branch_name"] == "main"


def test_file_endpoints_only_return_files_for_an_authorized_repository(client):
    owner, owner_headers = make_user(client, "files-owner@example.com")
    other, other_headers = make_user(client, "files-other@example.com")
    repository = make_repository(owner)
    file = ImportedRepositoryFile(
        repository_import_id=repository.id,
        path="src/main.py",
        file_name="main.py",
        file_extension=".py",
        language="Python",
        sha256="a" * 64,
        github_blob_sha="blob-sha",
        size_bytes=14,
        content="print('hello')\n",
        branch_name="main",
        commit_sha="commit-one",
    )
    repository.last_imported_commit_sha = "commit-one"
    repository.ingestion_status = "completed"
    db.session.add(file)
    db.session.commit()

    assert client.get(f"/api/github/repositories/{repository.id}/files").status_code == 401
    assert client.get(f"/api/github/repositories/{repository.id}/files", headers=other_headers).status_code == 404
    listing = client.get(f"/api/github/repositories/{repository.id}/files", headers=owner_headers)
    assert listing.status_code == 200
    assert listing.json["files"][0]["file_path"] == "src/main.py"
    assert "file_content" not in listing.json["files"][0]
    detail = client.get(f"/api/github/repositories/{repository.id}/files/{file.id}", headers=owner_headers)
    assert detail.status_code == 200
    assert detail.json["file"]["file_content"] == "print('hello')\n"
