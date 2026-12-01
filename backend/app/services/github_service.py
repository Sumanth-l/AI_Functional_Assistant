import hashlib
import io
import secrets
import zipfile
import base64
from datetime import datetime, timedelta, timezone
from pathlib import PurePosixPath
from urllib.parse import parse_qs, quote, urlencode, urlparse

import requests
from cryptography.fernet import Fernet, InvalidToken
from flask import current_app
from sqlalchemy.exc import SQLAlchemyError

from ..extensions import db
from ..models import GitHubConnection, GitHubOAuthState, ImportedRepositoryFile, RepositoryImport

GITHUB_API = "https://api.github.com"
GITHUB_AUTHORIZE = "https://github.com/login/oauth/authorize"
GITHUB_TOKEN = "https://github.com/login/oauth/access_token"
SKIP_DIRECTORY_NAMES = {
    ".git", "node_modules", "venv", ".venv", "__pycache__", "build", "dist",
    ".next", ".nuxt", "coverage", ".pytest_cache", ".mypy_cache", ".tox",
}


class GitHubServiceError(Exception):
    def __init__(self, message, status_code=502, retry_after=None):
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.retry_after = retry_after


class GitHubConfigurationError(Exception):
    pass


def _github_session():
    session = requests.Session()
    session.trust_env = current_app.config.get("GITHUB_USE_SYSTEM_PROXY", True)
    return session


def _now():
    return datetime.now(timezone.utc)


def _utc(value):
    return value.replace(tzinfo=timezone.utc) if value and value.tzinfo is None else value


def _fernet():
    key = current_app.config.get("GITHUB_TOKEN_ENCRYPTION_KEY")
    if not key:
        raise GitHubConfigurationError("GitHub token encryption is not configured.")
    try:
        return Fernet(key.encode("ascii"))
    except (ValueError, TypeError, UnicodeEncodeError) as error:
        raise GitHubConfigurationError("GitHub token encryption key is invalid.") from error


def encrypt_token(value):
    return _fernet().encrypt(value.encode("utf-8")).decode("ascii")


def decrypt_token(value):
    try:
        return _fernet().decrypt(value.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError, UnicodeEncodeError) as error:
        raise GitHubServiceError("GitHub credentials could not be decrypted. Reconnect your GitHub account.", 401) from error


def github_oauth_is_configured():
    return all(
        current_app.config.get(name)
        for name in ("GITHUB_CLIENT_ID", "GITHUB_CLIENT_SECRET", "GITHUB_CALLBACK_URL")
    )


def make_authorization_url(state):
    if not github_oauth_is_configured():
        raise GitHubConfigurationError("GitHub OAuth is not configured.")
    _fernet()  # Validate encryption setup before sending a user into OAuth.
    query = urlencode({
        "client_id": current_app.config["GITHUB_CLIENT_ID"],
        "redirect_uri": current_app.config["GITHUB_CALLBACK_URL"],
        "state": state,
        "allow_signup": "false",
    })
    return f"{GITHUB_AUTHORIZE}?{query}"


def create_oauth_state(user_id):
    state = secrets.token_urlsafe(32)
    state_hash = hashlib.sha256(state.encode("utf-8")).hexdigest()
    expires_at = _now() + timedelta(minutes=10)
    try:
        GitHubOAuthState.query.filter(GitHubOAuthState.expires_at < _now()).delete(synchronize_session=False)
        db.session.add(GitHubOAuthState(state_hash=state_hash, user_id=user_id, expires_at=expires_at))
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        raise
    return state


def consume_oauth_state(state):
    if not isinstance(state, str) or not 20 <= len(state) <= 256:
        return None
    digest = hashlib.sha256(state.encode("utf-8")).hexdigest()
    saved_state = GitHubOAuthState.query.filter_by(state_hash=digest).with_for_update().first()
    if not saved_state:
        return None
    user_id = saved_state.user_id if _utc(saved_state.expires_at) > _now() else None
    db.session.delete(saved_state)
    db.session.commit()
    return user_id


def exchange_oauth_code(code):
    if not github_oauth_is_configured():
        raise GitHubConfigurationError("GitHub OAuth is not configured.")
    try:
        with _github_session() as session:
            response = session.post(
                GITHUB_TOKEN,
                headers={"Accept": "application/json"},
                data={
                    "client_id": current_app.config["GITHUB_CLIENT_ID"],
                    "client_secret": current_app.config["GITHUB_CLIENT_SECRET"],
                    "code": code,
                    "redirect_uri": current_app.config["GITHUB_CALLBACK_URL"],
                },
                timeout=(5, 20),
            )
    except requests.RequestException as error:
        raise GitHubServiceError("Could not contact GitHub to complete authorization.", 502) from error
    if response.status_code != 200:
        raise GitHubServiceError("GitHub did not accept the authorization code.", 502)
    try:
        data = response.json()
    except ValueError as error:
        raise GitHubServiceError("GitHub returned an unreadable authorization response.", 502) from error
    if data.get("error") or not data.get("access_token"):
        raise GitHubServiceError("GitHub authorization was not completed. Please reconnect.", 401)
    return data


def save_connection(user_id, token_data, profile):
    if not isinstance(profile.get("id"), int) or not profile.get("login"):
        raise GitHubServiceError("GitHub returned an invalid account profile.", 502)
    access_token = token_data["access_token"]
    now = _now()
    connection = GitHubConnection.query.filter_by(user_id=user_id).first()
    if connection is None:
        connection = GitHubConnection(user_id=user_id)
        db.session.add(connection)
    connection.github_user_id = profile["id"]
    connection.github_login = profile["login"]
    connection.avatar_url = profile.get("avatar_url")
    connection.encrypted_access_token = encrypt_token(access_token)
    connection.encrypted_refresh_token = encrypt_token(token_data["refresh_token"]) if token_data.get("refresh_token") else None
    connection.token_expires_at = now + timedelta(seconds=int(token_data["expires_in"])) if token_data.get("expires_in") else None
    connection.refresh_token_expires_at = now + timedelta(seconds=int(token_data["refresh_token_expires_in"])) if token_data.get("refresh_token_expires_in") else None
    connection.status = "connected"
    connection.updated_at = now
    db.session.commit()
    return connection


def _response_error(response):
    if response.status_code == 401:
        return GitHubServiceError("GitHub authorization expired or was revoked. Reconnect your GitHub account.", 401)
    if response.status_code == 403:
        remaining = response.headers.get("X-RateLimit-Remaining")
        if remaining == "0":
            retry_after = response.headers.get("Retry-After") or response.headers.get("X-RateLimit-Reset")
            return GitHubServiceError("GitHub API rate limit reached. Please retry later.", 429, retry_after)
        return GitHubServiceError("GitHub denied access. Check the app's repository permissions.", 403)
    if response.status_code == 404:
        return GitHubServiceError("Repository or resource not found, or not accessible to this GitHub account.", 404)
    if response.status_code == 422:
        return GitHubServiceError("GitHub could not process this repository request.", 400)
    if response.status_code >= 500:
        return GitHubServiceError("GitHub is temporarily unavailable. Please retry later.", 502)
    return GitHubServiceError("GitHub could not complete the request.", 502)


class GitHubClient:
    def __init__(self, connection):
        self.connection = connection
        self.token = self._current_access_token()
        self.headers = {
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {self.token}",
            "X-GitHub-Api-Version": current_app.config["GITHUB_API_VERSION"],
        }

    def _refresh_tokens(self, refresh_token):
        if not github_oauth_is_configured():
            raise GitHubServiceError("GitHub authorization expired. Reconnect your GitHub account.", 401)
        try:
            with _github_session() as session:
                response = session.post(
                    GITHUB_TOKEN,
                    headers={"Accept": "application/json"},
                    data={
                        "client_id": current_app.config["GITHUB_CLIENT_ID"],
                        "client_secret": current_app.config["GITHUB_CLIENT_SECRET"],
                        "grant_type": "refresh_token",
                        "refresh_token": refresh_token,
                    },
                    timeout=(5, 20),
                )
        except requests.RequestException as error:
            raise GitHubServiceError("Could not refresh GitHub authorization.", 503) from error
        if response.status_code != 200:
            raise GitHubServiceError("GitHub authorization expired. Reconnect your GitHub account.", 401)
        try:
            tokens = response.json()
        except ValueError as error:
            raise GitHubServiceError("GitHub returned an unreadable token refresh response.", 502) from error
        if tokens.get("error") or not tokens.get("access_token"):
            raise GitHubServiceError("GitHub authorization expired. Reconnect your GitHub account.", 401)
        now = _now()
        self.connection.encrypted_access_token = encrypt_token(tokens["access_token"])
        if tokens.get("refresh_token"):
            self.connection.encrypted_refresh_token = encrypt_token(tokens["refresh_token"])
        self.connection.token_expires_at = now + timedelta(seconds=int(tokens["expires_in"])) if tokens.get("expires_in") else None
        self.connection.refresh_token_expires_at = now + timedelta(seconds=int(tokens["refresh_token_expires_in"])) if tokens.get("refresh_token_expires_in") else None
        self.connection.status = "connected"
        db.session.commit()
        return tokens["access_token"]

    def _current_access_token(self):
        token = decrypt_token(self.connection.encrypted_access_token)
        now = _now()
        if self.connection.token_expires_at and _utc(self.connection.token_expires_at) <= now + timedelta(minutes=2):
            if not self.connection.encrypted_refresh_token:
                raise GitHubServiceError("GitHub authorization expired. Reconnect your GitHub account.", 401)
            if self.connection.refresh_token_expires_at and _utc(self.connection.refresh_token_expires_at) <= now:
                raise GitHubServiceError("GitHub authorization expired. Reconnect your GitHub account.", 401)
            token = self._refresh_tokens(decrypt_token(self.connection.encrypted_refresh_token))
        return token

    def request_json(self, method, path, *, params=None):
        try:
            with _github_session() as session:
                response = session.request(
                    method,
                    f"{GITHUB_API}{path}",
                    headers=self.headers,
                    params=params,
                    timeout=(5, 30),
                )
        except requests.Timeout as error:
            raise GitHubServiceError("GitHub did not respond in time. Please retry.", 504) from error
        except requests.RequestException as error:
            raise GitHubServiceError("Could not connect to GitHub. Please retry.", 503) from error
        if not response.ok:
            failure = _response_error(response)
            if failure.status_code == 401:
                self.connection.status = "reauthorization_required"
                db.session.commit()
            raise failure
        try:
            return response.json(), response
        except ValueError as error:
            raise GitHubServiceError("GitHub returned an unreadable response.", 502) from error

    def account(self):
        data, _ = self.request_json("GET", "/user")
        return data

    @staticmethod
    def _profile_with_token(token):
        try:
            with _github_session() as session:
                response = session.get(
                    f"{GITHUB_API}/user",
                    headers={
                        "Accept": "application/vnd.github+json",
                        "Authorization": f"Bearer {token}",
                        "X-GitHub-Api-Version": current_app.config["GITHUB_API_VERSION"],
                    },
                    timeout=(5, 30),
                )
        except requests.RequestException as error:
            raise GitHubServiceError("Could not retrieve the GitHub account profile.", 503) from error
        if not response.ok:
            raise _response_error(response)
        try:
            return response.json()
        except ValueError as error:
            raise GitHubServiceError("GitHub returned an unreadable account profile.", 502) from error

    def repository_count(self):
        data, response = self.request_json(
            "GET",
            "/user/repos",
            params={
                "visibility": "all",
                "affiliation": "owner,collaborator,organization_member",
                "per_page": 1,
                "page": 1,
            },
        )
        last = response.links.get("last", {}).get("url")
        if not last:
            return len(data)
        last_page = parse_qs(urlparse(last).query).get("page", [None])[0]
        try:
            return max(0, int(last_page)) if last_page is not None else len(data)
        except ValueError:
            return len(data)

    def list_repositories(self, page, per_page):
        data, response = self.request_json(
            "GET",
            "/user/repos",
            params={
                "visibility": "all",
                "affiliation": "owner,collaborator,organization_member",
                "sort": "updated",
                "per_page": per_page,
                "page": page,
            },
        )
        return [self.repository_summary(repo) for repo in data], "next" in response.links

    def repository(self, owner, name):
        data, _ = self.request_json("GET", f"/repos/{quote(owner, safe='')}/{quote(name, safe='')}")
        return self.repository_summary(data)

    @staticmethod
    def repository_summary(repo):
        return {
            "id": repo.get("id"),
            "name": repo.get("name"),
            "full_name": repo.get("full_name"),
            "owner": (repo.get("owner") or {}).get("login"),
            "description": repo.get("description"),
            "visibility": "private" if repo.get("private") or repo.get("visibility") in {"private", "internal"} else "public",
            "private": bool(repo.get("private")),
            "language": repo.get("language"),
            "default_branch": repo.get("default_branch"),
            "html_url": repo.get("html_url"),
            "updated_at": repo.get("updated_at"),
            "size": repo.get("size", 0),
        }

    def list_branches(self, owner, name, page, per_page):
        data, response = self.request_json(
            "GET",
            f"/repos/{quote(owner, safe='')}/{quote(name, safe='')}/branches",
            params={"per_page": per_page, "page": page},
        )
        branches = [
            {"name": branch.get("name"), "commit_sha": (branch.get("commit") or {}).get("sha"), "protected": bool(branch.get("protected"))}
            for branch in data
        ]
        return branches, "next" in response.links

    def branch(self, owner, name, branch_name):
        data, _ = self.request_json(
            "GET",
            f"/repos/{quote(owner, safe='')}/{quote(name, safe='')}/branches/{quote(branch_name, safe='')}",
        )
        return {"name": data.get("name"), "commit_sha": (data.get("commit") or {}).get("sha")}

    def tree(self, owner, name, commit_sha):
        data, _ = self.request_json(
            "GET",
            f"/repos/{quote(owner, safe='')}/{quote(name, safe='')}/git/trees/{quote(commit_sha, safe='')}",
            params={"recursive": "1"},
        )
        return data

    def blob(self, owner, name, blob_sha):
        data, _ = self.request_json(
            "GET",
            f"/repos/{quote(owner, safe='')}/{quote(name, safe='')}/git/blobs/{quote(blob_sha, safe='')}",
        )
        if data.get("encoding") != "base64" or not isinstance(data.get("content"), str):
            raise GitHubServiceError("GitHub returned an unsupported file encoding.", 502)
        try:
            return base64.b64decode(data["content"], validate=False)
        except (ValueError, TypeError) as error:
            raise GitHubServiceError("GitHub returned an invalid file payload.", 502) from error
    def download_archive(self, owner, name, branch_name):
        path = f"{GITHUB_API}/repos/{quote(owner, safe='')}/{quote(name, safe='')}/zipball/{quote(branch_name, safe='')}"
        archive_limit = current_app.config["GITHUB_MAX_ARCHIVE_BYTES"]
        session = None
        try:
            session = _github_session()
            response = session.get(path, headers=self.headers, stream=True, timeout=(5, 90), allow_redirects=True)
        except requests.Timeout as error:
            if session:
                session.close()
            raise GitHubServiceError("GitHub repository download timed out.", 504) from error
        except requests.RequestException as error:
            if session:
                session.close()
            raise GitHubServiceError("Could not download the repository from GitHub.", 503) from error
        if not response.ok:
            raise _response_error(response)
        content_length = response.headers.get("Content-Length")
        if content_length and int(content_length) > archive_limit:
            raise GitHubServiceError("Repository archive exceeds the configured download limit.", 413)
        chunks = []
        total = 0
        try:
            for chunk in response.iter_content(chunk_size=1024 * 128):
                if not chunk:
                    continue
                total += len(chunk)
                if total > archive_limit:
                    raise GitHubServiceError("Repository archive exceeds the configured download limit.", 413)
                chunks.append(chunk)
        finally:
            response.close()
            session.close()
        return b"".join(chunks)


def validate_repository_access(client, owner, name):
    """Verify repository visibility to this GitHub App user and load metadata only."""
    repository = client.repository(owner, name)
    required_fields = ("id", "name", "owner", "full_name", "html_url", "default_branch")
    if any(not repository.get(field) for field in required_fields):
        raise GitHubServiceError("GitHub did not return all required repository metadata.", 502)
    branch = client.branch(repository["owner"], repository["name"], repository["default_branch"])
    latest_commit_sha = branch.get("commit_sha")
    if not latest_commit_sha:
        raise GitHubServiceError("The repository default branch has no commit to validate yet.", 422)
    repository["latest_commit_sha"] = latest_commit_sha
    return repository


def extract_text_files(archive_bytes):
    max_total = current_app.config["GITHUB_MAX_IMPORT_BYTES"]
    max_file = current_app.config["GITHUB_MAX_SOURCE_FILE_BYTES"]
    max_files = current_app.config["GITHUB_MAX_IMPORT_FILES"]
    output = []
    stored_bytes = 0
    try:
        archive = zipfile.ZipFile(io.BytesIO(archive_bytes))
        entries = archive.infolist()
    except (zipfile.BadZipFile, OSError) as error:
        raise GitHubServiceError("GitHub returned an invalid repository archive.", 502) from error
    uncompressed_size = sum(entry.file_size for entry in entries)
    if uncompressed_size > max_total * 8:
        raise GitHubServiceError("Repository expands beyond the configured import limit.", 413)

    for entry in entries:
        if entry.is_dir() or entry.file_size > max_file:
            continue
        mode = (entry.external_attr >> 16) & 0o170000
        if mode == 0o120000:
            continue
        path_parts = PurePosixPath(entry.filename).parts
        if "\\\\" in entry.filename or len(path_parts) < 2 or path_parts[0].startswith("/") or ".." in path_parts:
            continue
        if any(part.lower() in SKIP_DIRECTORY_NAMES for part in path_parts[1:-1]):
            continue
        relative_path = PurePosixPath(*path_parts[1:]).as_posix()
        if not relative_path or relative_path.startswith("/"):
            continue
        try:
            raw = archive.read(entry)
        except (OSError, RuntimeError, zipfile.BadZipFile):
            continue
        if b"\x00" in raw:
            continue
        try:
            content = raw.decode("utf-8")
        except UnicodeDecodeError:
            continue
        stored_size = len(raw)
        if stored_bytes + stored_size > max_total:
            raise GitHubServiceError("Repository source files exceed the configured import limit.", 413)
        output.append({
            "path": relative_path,
            "sha256": hashlib.sha256(raw).hexdigest(),
            "size_bytes": stored_size,
            "content": content,
        })
        stored_bytes += stored_size
        if len(output) > max_files:
            raise GitHubServiceError("Repository contains more source files than the configured import limit.", 413)
    return output, stored_bytes


def apply_repository_import(project, repository, branch, commit_sha, source_files, total_bytes):
    imported = project.repository_import
    if imported is None:
        imported = RepositoryImport(project_id=project.id)
        db.session.add(imported)
    imported.github_owner = repository["owner"]
    imported.repository_name = repository["name"]
    imported.github_repository_id = repository["id"]
    imported.repository_url = repository["html_url"]
    imported.selected_branch = branch
    imported.default_branch = repository["default_branch"] or branch
    imported.visibility = repository["visibility"]
    imported.import_status = "completed"
    imported.last_imported_commit_sha = commit_sha
    imported.last_imported_at = _now()
    imported.file_count = len(source_files)
    imported.total_bytes = total_bytes
    imported.error_message = None
    project.repository_url = repository["html_url"]
    db.session.flush()
    ImportedRepositoryFile.query.filter_by(repository_import_id=imported.id).delete(synchronize_session=False)
    db.session.add_all([
        ImportedRepositoryFile(repository_import_id=imported.id, **source_file)
        for source_file in source_files
    ])
    db.session.commit()
    return imported
