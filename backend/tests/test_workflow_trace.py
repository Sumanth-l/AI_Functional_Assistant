from types import SimpleNamespace

from app.services.workflow_analysis_service import analyze_workflows


def _file(path, content):
    return SimpleNamespace(path=path, content=content)


def _ev(path, line, description):
    return {"file_path": path, "line_start": line, "line_end": line, "description": description}


def _endpoint(path="/api/accounts/register", method="POST", **overrides):
    endpoint = {
        "method": method,
        "path": path,
        "file_path": "backend/routes/accounts.ts",
        "line_start": 1,
        "line_end": 1,
        "evidence": [_ev("backend/routes/accounts.ts", 1, "Extracted backend route")],
        "mount_evidence": [_ev("backend/server.ts", 1, "Router mount")],
        "frontend_api_evidence": [_ev("web/services/accountApi.ts", 5, "Frontend POST API request")],
        "frontend_action_evidence": [_ev("web/pages/RegisterPage.tsx", 9,
            "Frontend action invokes API client operation: register")],
        "backend_trace": {
            "controllers": [{"name": "register", "file_path": "backend/controllers/accountController.ts",
                "evidence": {"file_path": "backend/controllers/accountController.ts", "line_start": 1,
                    "line_end": 5, "description": "Backend request handler: register"}}],
            "services": [{"name": "register", "file_path": "backend/services/accountService.ts",
                "evidence": {"file_path": "backend/services/accountService.ts", "line_start": 1,
                    "line_end": 3, "description": "Backend service operation: register"}}],
            "database_operations": [{"name": "create", "file_path": "backend/services/accountService.ts",
                "evidence": _ev("backend/services/accountService.ts", 2, "Database operation: create")}],
        },
    }
    endpoint.update(overrides)
    return endpoint


def test_complete_workflow_records_only_source_evidenced_stages():
    files = [
        _file("web/pages/RegisterPage.tsx", """\
function submit() {
  if (!email) return setError('Email required');
  accountApi.register({ email });
}
"""),
        _file("web/services/accountApi.ts", "apiRequest('/api/accounts/register', { method: 'POST' });\n"),
        _file("backend/server.ts", "app.use('/api/accounts', accountRouter);\n"),
        _file("backend/routes/accounts.ts", "router.post('/register', authenticate, accountController.register);\n"),
        _file("backend/controllers/accountController.ts", """\
async function register(req, res) {
  if (!req.body.email) return res.status(400).json({ error: 'Email required' });
  await accountService.register(req.body);
  return res.status(201).json({ ok: true });
}
"""),
        _file("backend/services/accountService.ts", """\
async function register(data) {
  return db.accounts.create(data);
}
"""),
    ]

    workflow = analyze_workflows(files, [], [_endpoint()], [])[0]

    assert workflow["evidence_status"] == "confirmed"
    assert workflow["name"] == "Register"
    assert workflow["coverage_gaps"] == []
    actions = [step["actor_action"] for step in workflow["steps"]]
    assert "User performs the evidenced frontend action" in actions
    assert "Authentication and authorization references" in actions
    assert "Read or change application data" in actions
    assert "Return a success response" in actions
    assert "Handle an error response" in actions
    assert "Invoke an evidenced integration" not in actions


def test_incomplete_workflow_is_marked_partial_without_invented_steps():
    endpoint = _endpoint(frontend_api_evidence=[], frontend_action_evidence=[],
        backend_trace={"controllers": [], "services": [], "database_operations": []})
    files = [_file("backend/routes/accounts.ts", "router.post('/register', register);\n")]

    workflow = analyze_workflows(files, [], [endpoint], [])[0]

    assert workflow["evidence_status"] == "partial"
    assert "frontend action not identified" in workflow["coverage_gaps"]
    assert "database operation not identified" in workflow["coverage_gaps"]
    assert all("database" not in step["actor_action"].lower() for step in workflow["steps"])
    assert all(step["actor_action"] not in {"Authentication and authorization references", "Read or change application data",
        "Invoke an evidenced integration"} for step in workflow["steps"])


def test_chatbot_authentication_workflows_are_named_from_endpoint_evidence():
    auth_routes = [
        ("/api/auth/register", "register"),
        ("/api/auth/login", "login"),
        ("/api/auth/logout", "logout"),
        ("/api/auth/refresh", "refresh"),
    ]
    endpoints = []
    for path, operation in auth_routes:
        endpoint = _endpoint(path=path)
        endpoint["backend_trace"]["controllers"] = [{"name": operation, "file_path": "backend/auth.controller.ts",
            "evidence": _ev("backend/auth.controller.ts", 1, "Backend request handler")}]
        endpoint["frontend_action_evidence"] = [_ev("frontend/authPage.tsx", 2,
            f"Frontend action invokes API client operation: {operation}")]
        endpoints.append(endpoint)

    workflows = analyze_workflows([_file("backend/routes/auth.ts", "router.post('/auth', controller);\n")],
        [], endpoints, [])

    assert [workflow["name"] for workflow in workflows] == ["Register", "Login", "Logout", "Refresh"]
    assert all(workflow["evidence_status"] == "confirmed" for workflow in workflows)
    assert len({workflow["workflow_key"] for workflow in workflows}) == 4


def test_existing_javascript_style_endpoint_remains_analyzable():
    endpoint = _endpoint(path="/api/orders/:id", method="PATCH")
    endpoint["backend_trace"]["controllers"][0]["name"] = "updateOrder"
    files = [_file("client/src/orders.js", "dispatch(updateOrder(order));\n")]

    workflow = analyze_workflows(files, [], [endpoint], [])[0]

    assert workflow["name"] == "Update Order"
    assert any(step["api_endpoint"] == "PATCH /api/orders/:id" for step in workflow["steps"])


def test_client_side_filter_workflow_is_detected_without_repository_specific_paths():
    files = [
        _file("src/orders/orderSelectors.ts", "export const selectVisibleOrders = (orders, filter) => orders.filter(order => filter === 'all' || order.status === filter);\n"),
        _file("src/orders/OrderList.tsx", "import { selectVisibleOrders } from './orderSelectors';\nfunction changeFilter(value) { setOrderFilter(value); }\nconst visible = selectVisibleOrders(orders, orderFilter);\n"),
    ]

    workflows = analyze_workflows(files, [], [], [])

    assert len(workflows) == 1
    assert workflows[0]["name"] == "Filter visible orders"
    assert workflows[0]["evidence_status"] == "confirmed"
    assert [step["actor_action"] for step in workflows[0]["steps"]] == [
        "Change the collection filter", "Compute the filtered collection"]
