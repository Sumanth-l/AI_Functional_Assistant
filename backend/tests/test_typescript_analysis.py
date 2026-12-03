from types import SimpleNamespace

from app.services.feature_analysis_service import extract_api_endpoints
from app.services.typescript_integration_service import (api_paths_match, extract_frontend_api_calls,
    resolve_router_mounts)


def _file(path, content):
    return SimpleNamespace(path=path, content=content)


def test_typescript_server_mount_resolves_named_router_through_barrel_export():
    files = [
        _file("backend/server.ts", "import { accountRouter } from './modules/accounts';\napp.use('/api/accounts', accountRouter);\n"),
        _file("backend/modules/accounts/index.ts", "export { default as accountRouter } from './account.routes';\n"),
        _file("backend/modules/accounts/account.routes.ts", "import { accountController } from './account.controller';\nrouter.post('/register', accountController.register);\n"),
        _file("backend/modules/accounts/account.controller.ts", "export const accountController = {};\n"),
    ]

    mounts = resolve_router_mounts(files)

    assert mounts["backend/modules/accounts/account.routes.ts"][0]["prefix"] == "/api/accounts"
    assert mounts["backend/modules/accounts/account.routes.ts"][0]["evidence"][0]["file_path"] == "backend/server.ts"


def test_nested_typescript_router_mounts_compose_prefixes():
    files = [
        _file("server.ts", "import apiRouter from './routes';\napp.use('/api/v2', apiRouter);\n"),
        _file("routes/index.ts", "import { userRouter } from './users';\nrouter.use('/users', userRouter);\nexport default router;\n"),
        _file("routes/users.ts", "export const userRouter = Router();\nuserRouter.get('/:id', getUser);\n"),
    ]

    mounts = resolve_router_mounts(files)

    assert mounts["routes/users.ts"][0]["prefix"] == "/api/v2/users"
    assert len(mounts["routes/users.ts"][0]["evidence"]) == 2


def test_frontend_api_request_axios_fetch_and_url_templates_are_recognized():
    files = [_file("client/api.ts", """\
import axios from 'axios';
apiRequest<Account>('/api/accounts', { method: 'POST', body: input });
axios.get(`/api/accounts/${accountId}`);
fetch('/api/accounts', { method: 'POST' });
axios({ url: '/api/accounts', method: 'DELETE' });
""")]

    calls = extract_frontend_api_calls(files)
    actual = {(item["method"], item["path"]) for item in calls}

    assert {("POST", "/api/accounts"), ("GET", "/api/accounts/:param"), ("DELETE", "/api/accounts")} <= actual
    assert api_paths_match("/api/accounts/:id", "/api/accounts/${encodeURIComponent(accountId)}")


def test_api_request_method_is_scoped_to_its_call():
    files = [_file("client/authApi.ts", """\
apiRequest('/api/auth/me');
apiRequest('/api/auth/logout', { method: 'POST' });
""")]

    calls = extract_frontend_api_calls(files)

    assert [(item["method"], item["path"]) for item in calls] == [
        ("GET", "/api/auth/me"),
        ("POST", "/api/auth/logout"),
    ]


def test_endpoint_links_frontend_client_controller_service_and_database_evidence():
    files = [
        _file("server.ts", "import { accountRouter } from './modules/accounts';\napp.use('/api/accounts', accountRouter);\n"),
        _file("modules/accounts/index.ts", "export { default as accountRouter } from './account.routes';\n"),
        _file("modules/accounts/account.routes.ts", "import { accountController } from './account.controller';\nrouter.post('/register', accountController.register);\n"),
        _file("modules/accounts/account.controller.ts", """\
import { accountService } from './account.service';
export class AccountController {
  async register(request, response) {
    return accountService.register(request.body);
  }
}
export const accountController = new AccountController();
"""),
        _file("modules/accounts/account.service.ts", """\
import db from '../database';
export class AccountService {
  async register(data) {
    return db.accounts.create(data);
  }
}
export const accountService = new AccountService();
"""),
        _file("modules/database.ts", "export default {};\n"),
        _file("web/services/accountApi.ts", "export const accountApi = { register: (data) => apiRequest('/api/accounts/register', { method: 'POST', body: data }) };\n"),
        _file("web/pages/RegisterForm.tsx", "import { accountApi } from '../services/accountApi';\nfunction submit() { accountApi.register(formData); }\n"),
    ]
    entities = [
        SimpleNamespace(entity_type="api_route", name="POST /register", file_path="modules/accounts/account.routes.ts",
            line_start=2, line_end=2),
        SimpleNamespace(entity_type="method", name="register", file_path="modules/accounts/account.controller.ts",
            line_start=3, line_end=5),
        SimpleNamespace(entity_type="method", name="register", file_path="modules/accounts/account.service.ts",
            line_start=3, line_end=5),
    ]

    endpoints = extract_api_endpoints(files, entities)

    assert len(endpoints) == 1
    endpoint = endpoints[0]
    assert endpoint["path"] == "/api/accounts/register"
    assert endpoint["frontend_api_evidence"][0]["file_path"] == "web/services/accountApi.ts"
    assert endpoint["frontend_action_evidence"][0]["file_path"] == "web/pages/RegisterForm.tsx"
    assert endpoint["backend_trace"]["controllers"][0]["file_path"] == "modules/accounts/account.controller.ts"
    assert endpoint["backend_trace"]["services"][0]["file_path"] == "modules/accounts/account.service.ts"
    assert endpoint["backend_trace"]["database_operations"][0]["name"].lower() == "create"


def test_existing_javascript_commonjs_mounts_still_resolve():
    files = [
        _file("server.js", "const userRoutes = require('./routes/users');\napp.use('/api/users', userRoutes);\n"),
        _file("routes/users.js", "router.get('/:id', getUser);\n"),
    ]

    mounts = resolve_router_mounts(files)
    endpoint = SimpleNamespace(entity_type="api_route", name="GET /:id", file_path="routes/users.js",
        line_start=1, line_end=1)
    endpoints = extract_api_endpoints(files, [endpoint])

    assert mounts["routes/users.js"][0]["prefix"] == "/api/users"
    assert endpoints[0]["path"] == "/api/users/:id"
