from types import SimpleNamespace

from app.services.dependency_graph_service import build_dependency_graph


REPO, PROJECT, COMMIT = 12, 4, "commit-current"


def _record(**values):
    return SimpleNamespace(**values)


def _evidence(path, line, description="source evidence"):
    return {"file_path": path, "line_start": line, "line_end": line, "description": description}


def _scoped(**values):
    return _record(repository_import_id=REPO, project_id=PROJECT, commit_sha=COMMIT, **values)


def _fixture_records():
    modules = [
        _scoped(id=1, module_key="web", name="Web", evidence_files=["web/api.ts", "web/register.ts"]),
        _scoped(id=2, module_key="server", name="Server", evidence_files=["server/routes.ts", "server/auth.ts"]),
    ]
    entities = [
        _scoped(id=101, file_path="web/api.ts", entity_type="function", name="register", line_start=2, line_end=2, module_id=1),
        _scoped(id=102, file_path="web/register.ts", entity_type="react_component", name="RegisterPage", line_start=4, line_end=7, module_id=1),
        _scoped(id=103, file_path="server/routes.ts", entity_type="api_route", name="POST /register", line_start=3, line_end=3, module_id=2),
        _scoped(id=104, file_path="server/auth.ts", entity_type="method", name="register", line_start=5, line_end=9, module_id=2),
        _scoped(id=105, file_path="server/auth.ts", entity_type="method", name="createAccount", line_start=12, line_end=16, module_id=2),
        _scoped(id=106, file_path="server/schema.prisma", entity_type="database_model", name="Account", line_start=1, line_end=1, module_id=2),
    ]
    source_files = [
        _scoped(path="web/api.ts"), _scoped(path="web/register.ts"),
        _scoped(path="server/routes.ts"), _scoped(path="server/auth.ts"),
        _scoped(path="server/schema.prisma"),
    ]
    evidence = {
        "mount": _evidence("server/index.ts", 8, "router mount"),
        "route": _evidence("server/routes.ts", 3, "route declaration"),
        "client": _evidence("web/api.ts", 2, "frontend API request"),
        "action": _evidence("web/register.ts", 6, "registration action"),
        "controller": _evidence("server/auth.ts", 5, "controller method"),
        "service": _evidence("server/auth.ts", 12, "service method"),
        "database": _evidence("server/auth.ts", 14, "Prisma operation"),
        "model": _evidence("server/schema.prisma", 1, "Prisma Account model"),
    }
    endpoint = {"method": "POST", "path": "/api/accounts/register", "file_path": "server/routes.ts",
        "line_start": 3, "line_end": 3, "evidence": [evidence["route"]], "mount_evidence": [evidence["mount"]],
        "frontend_api_evidence": [evidence["client"]], "backend_trace": {
            "controllers": [{"name": "register", "file_path": "server/auth.ts", "evidence": evidence["controller"]}],
            "services": [{"name": "createAccount", "file_path": "server/auth.ts", "evidence": evidence["service"]}],
            "database_operations": [{"name": "create", "file_path": "server/auth.ts", "evidence": evidence["database"],
                "orm": "prisma", "model_name": "Account", "schema_evidence": [evidence["model"]], "model_relationships": []}],
        }}
    features = [_scoped(id=201, feature_key="account", name="Account registration", module_id=1,
        evidence=[evidence["action"]], api_endpoints=[endpoint])]
    workflows = [_scoped(id=301, workflow_key="register-account", name="Register account", module_id=1,
        evidence=[evidence["action"]])]
    steps = [
        _scoped(id=401, workflow_id=301, step_order=1, actor_action="Submit registration", system_action="Call API",
            api_endpoint="POST /api/accounts/register", evidence=[evidence["action"]]),
        _scoped(id=402, workflow_id=301, step_order=2, actor_action="Persist account", system_action="Create Account",
            api_endpoint=None, evidence=[evidence["database"]]),
    ]
    return modules, entities, source_files, endpoint, features, workflows, steps, evidence


def test_builds_nodes_and_verified_edges_with_forward_and_reverse_adjacency():
    modules, entities, files, endpoint, features, workflows, steps, refs = _fixture_records()
    relations = [_scoped(source_module_id=1, target_module_id=2, relationship_type="calls_api",
        evidence=[refs["client"], refs["route"]])]

    graph = build_dependency_graph(repository_id=REPO, project_id=PROJECT, commit_sha=COMMIT,
        code_entities=entities, modules=modules, source_files=files, module_relationships=relations,
        features=features, workflows=workflows, workflow_steps=steps)

    assert graph["nodes"]["code_entity:103"]["entity_type"] == "api_route"
    assert graph["nodes"]["code_entity:103"]["identifier"] == 103
    assert graph["nodes"]["code_entity:103"]["file_path"] == "server/routes.ts"
    assert graph["nodes"]["code_entity:103"]["line_start"] == 3
    edge_types = {edge["relationship_type"] for edge in graph["edges"]}
    assert {"calls_api", "frontend_api_calls_route", "route_dispatches_to_controller",
        "controller_calls_service", "service_performs_database_operation",
        "database_operation_targets_model", "workflow_contains_step",
        "workflow_step_calls_route", "workflow_step_precedes"}.issubset(edge_types)
    assert all(edge["verification_status"] == "verified" and edge["evidence"] for edge in graph["edges"])
    route_node = "code_entity:103"
    assert any(edge["source"] == route_node for edge in graph["adjacency_forward"][route_node])
    assert any(edge["target"] == route_node for edge in graph["adjacency_reverse"][route_node])
    assert graph["repository_id"] == REPO and graph["project_id"] == PROJECT and graph["commit_sha"] == COMMIT


def test_duplicate_edges_merge_evidence_and_cyclic_edges_are_safe():
    modules = [
        _scoped(id=1, module_key="a", name="A", evidence_files=[]),
        _scoped(id=2, module_key="b", name="B", evidence_files=[]),
    ]
    first = _scoped(source_module_id=1, target_module_id=2, relationship_type="imports",
        evidence=[_evidence("a/index.ts", 1, "first import")])
    duplicate = _scoped(source_module_id=1, target_module_id=2, relationship_type="imports",
        evidence=[_evidence("a/index.ts", 2, "second import")])
    reverse = _scoped(source_module_id=2, target_module_id=1, relationship_type="imports",
        evidence=[_evidence("b/index.ts", 3, "reverse import")])

    graph = build_dependency_graph(repository_id=REPO, project_id=PROJECT, commit_sha=COMMIT,
        modules=modules, module_relationships=[first, duplicate, reverse])

    assert len(graph["edges"]) == 2
    forward = next(edge for edge in graph["edges"] if edge["source"] == "module:1")
    assert len(forward["evidence"]) == 2
    assert len(graph["adjacency_forward"]["module:1"]) == 1
    assert len(graph["adjacency_reverse"]["module:1"]) == 1


def test_missing_module_targets_are_reported_without_dangling_edges():
    relation = _scoped(source_module_id=1, target_module_id=999, relationship_type="imports",
        evidence=[_evidence("a/index.ts", 1)])
    source = _scoped(id=1, module_key="a", name="A", evidence_files=[])

    graph = build_dependency_graph(repository_id=REPO, project_id=PROJECT, commit_sha=COMMIT,
        modules=[source], module_relationships=[relation])

    assert graph["edges"] == []
    assert graph["missing_targets"][0]["relationship_type"] == "imports"
    assert graph["missing_targets"][0]["target"] == "module:999"


def test_repository_project_and_commit_isolation_filters_every_record_type():
    modules, entities, files, _endpoint, features, workflows, steps, _refs = _fixture_records()
    stale_module = _record(id=90, repository_import_id=REPO, project_id=PROJECT, commit_sha="older-commit",
        module_key="old", name="Old", evidence_files=[])
    stale_entity = _record(id=91, repository_import_id=REPO + 1, project_id=PROJECT, commit_sha=COMMIT,
        file_path="other/secret.ts", entity_type="function", name="unrelated", line_start=1, line_end=1)
    stale_feature = _record(id=92, repository_import_id=REPO, project_id=PROJECT + 1, commit_sha=COMMIT,
        feature_key="other", name="Other", module_id=1, api_endpoints=[])
    stale_relation = _record(repository_import_id=REPO, project_id=PROJECT, commit_sha="older-commit",
        source_module_id=1, target_module_id=2, relationship_type="imports", evidence=[])

    graph = build_dependency_graph(repository_id=REPO, project_id=PROJECT, commit_sha=COMMIT,
        modules=modules + [stale_module], code_entities=entities + [stale_entity],
        source_files=files, module_relationships=[stale_relation],
        features=features + [stale_feature], workflows=workflows, workflow_steps=steps)

    assert "module:90" not in graph["nodes"]
    assert "code_entity:91" not in graph["nodes"]
    assert "feature:92" not in graph["nodes"]
    assert all(node["repository_id"] == REPO and node["project_id"] == PROJECT and
        node["commit_sha"] == COMMIT for node in graph["nodes"].values())
    assert all(edge["source"] in graph["nodes"] and edge["target"] in graph["nodes"] for edge in graph["edges"])


def test_requires_repository_and_commit_scope():
    try:
        build_dependency_graph(repository_id=REPO, project_id=PROJECT, commit_sha="")
    except ValueError as error:
        assert "commit_sha" in str(error)
    else:
        raise AssertionError("Expected an explicit commit scope")
