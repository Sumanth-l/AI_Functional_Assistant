import pytest

from app.services.dependency_graph_service import traverse_dependency_graph_dfs


SCOPE = {"repository_id": 7, "project_id": 3, "commit_sha": "dfs-commit"}


def _edge(source, target, *, verified=True, scope=None):
    return {"source": source, "target": target, "relationship_type": f"{source}_to_{target}",
        "evidence": [{"file_path": f"{source}.ts", "line_start": 4, "line_end": 4,
                      "description": f"{source} references {target}"}],
        "verification_status": "verified" if verified else "inferred", **(scope or {})}


def _graph(nodes, edges):
    graph_nodes = {node_id: {"id": node_id, "entity_type": "function", "identifier": node_id,
        "name": node_id, "file_path": f"{node_id}.ts", "line_start": 1, "line_end": 8,
        **SCOPE} for node_id in nodes}
    graph = {**SCOPE, "nodes": graph_nodes, "adjacency_forward": {}, "adjacency_reverse": {}, "edges": []}
    for node_id in graph_nodes:
        graph["adjacency_forward"][node_id] = []
        graph["adjacency_reverse"][node_id] = []
    for edge in edges:
        graph["edges"].append(edge)
        graph["adjacency_forward"].setdefault(edge["source"], []).append(edge)
        graph["adjacency_reverse"].setdefault(edge["target"], []).append(edge)
    return graph


def test_dfs_linear_forward_order_depth_and_evidence_path():
    graph = _graph(["a", "b", "c"], [_edge("a", "b"), _edge("b", "c")])

    result = traverse_dependency_graph_dfs(graph, "a", direction="forward", max_depth=4, max_results=10)

    assert [(item["node_id"], item["depth"]) for item in result] == [("a", 0), ("b", 1), ("c", 2)]
    assert [(edge["source"], edge["target"]) for edge in result[2]["path"]] == [("a", "b"), ("b", "c")]
    assert [edge["evidence"][0]["description"] for edge in result[2]["path"]] == [
        "a references b", "b references c"]


def test_dfs_branching_order_prefers_the_deep_branch_before_siblings():
    graph = _graph(["a", "b", "c", "d", "e"], [
        _edge("a", "b"), _edge("a", "c"), _edge("b", "d"), _edge("c", "e")])

    result = traverse_dependency_graph_dfs(graph, "a", max_depth=4, max_results=10)

    assert [item["node_id"] for item in result] == ["a", "b", "d", "c", "e"]
    assert [item["depth"] for item in result] == [0, 1, 2, 1, 2]
    assert result[2]["path"][-1]["evidence"][0]["description"] == "b references d"


def test_dfs_reverse_direction_finds_dependents_with_original_edge_evidence():
    graph = _graph(["page", "client", "route"], [_edge("page", "client"), _edge("client", "route")])

    result = traverse_dependency_graph_dfs(graph, "route", direction="reverse", max_depth=3, max_results=10)

    assert [item["node_id"] for item in result] == ["route", "client", "page"]
    assert result[1]["path"][0]["source"] == "client"
    assert result[1]["path"][0]["target"] == "route"
    assert result[1]["path"][0]["traversal_direction"] == "reverse"
    assert result[1]["path"][0]["evidence"][0]["description"] == "client references route"


def test_dfs_cycle_is_safe_and_shared_node_uses_first_dfs_path():
    graph = _graph(["a", "b", "c", "d"], [
        _edge("a", "b"), _edge("a", "c"), _edge("b", "a"),
        _edge("b", "c"), _edge("b", "d"), _edge("c", "d")])

    result = traverse_dependency_graph_dfs(graph, "a", max_depth=20, max_results=20)
    by_id = {item["node_id"]: item for item in result}

    assert [item["node_id"] for item in result] == ["a", "b", "c", "d"]
    assert len(by_id) == len(result)
    assert by_id["c"]["depth"] == 2
    assert [(edge["source"], edge["target"]) for edge in by_id["c"]["path"]] == [("a", "b"), ("b", "c")]


def test_dfs_depth_and_result_limits_include_the_start_node():
    graph = _graph(["a", "b", "c", "d"], [_edge("a", "b"), _edge("b", "c"), _edge("c", "d")])

    depth_limited = traverse_dependency_graph_dfs(graph, "a", max_depth=1, max_results=10)
    result_limited = traverse_dependency_graph_dfs(graph, "a", max_depth=10, max_results=2)

    assert [(item["node_id"], item["depth"]) for item in depth_limited] == [("a", 0), ("b", 1)]
    assert [item["node_id"] for item in result_limited] == ["a", "b"]


def test_dfs_empty_or_invalid_start_returns_empty_list():
    graph = _graph(["a"], [])

    assert traverse_dependency_graph_dfs(graph, "not-present") == []
    assert traverse_dependency_graph_dfs({**SCOPE, "nodes": {}, "adjacency_forward": {},
        "adjacency_reverse": {}}, "a") == []


def test_dfs_skips_unverified_edges_and_filters_repository_project_and_commit_scope():
    graph = _graph(["a", "b", "unverified", "wrong-repo", "wrong-project", "wrong-commit"], [
        _edge("a", "b"),
        _edge("a", "unverified", verified=False),
        _edge("a", "wrong-repo", scope={"repository_id": 99}),
        _edge("a", "wrong-project", scope={"project_id": 99}),
        _edge("a", "wrong-commit", scope={"commit_sha": "older-commit"}),
    ])
    graph["nodes"]["wrong-commit"]["commit_sha"] = "older-commit"

    result = traverse_dependency_graph_dfs(graph, "a")

    assert [item["node_id"] for item in result] == ["a", "b"]


def test_dfs_rejects_invalid_direction_and_negative_limits():
    graph = _graph(["a"], [])
    with pytest.raises(ValueError, match="direction"):
        traverse_dependency_graph_dfs(graph, "a", direction="sideways")
    with pytest.raises(ValueError, match="max_depth"):
        traverse_dependency_graph_dfs(graph, "a", max_depth=-1)
    with pytest.raises(ValueError, match="max_results"):
        traverse_dependency_graph_dfs(graph, "a", max_results=-1)
