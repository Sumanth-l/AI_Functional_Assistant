import pytest

from app.services.dependency_graph_service import traverse_dependency_graph


SCOPE = {"repository_id": 10, "project_id": 6, "commit_sha": "sha-current"}


def _edge(source, target, relationship_type=None, *, verified=True):
    return {"source": source, "target": target, "relationship_type": relationship_type or f"{source}_to_{target}",
        "evidence": [{"file_path": f"{source}.ts", "line_start": 2, "line_end": 2,
                      "description": f"{source} references {target}"}],
        "verification_status": "verified" if verified else "inferred"}


def _graph(node_ids, edge_pairs):
    nodes = {node_id: {"id": node_id, "entity_type": "function", "identifier": node_id,
        "name": node_id, "file_path": f"{node_id}.ts", "line_start": 1, "line_end": 3,
        **SCOPE} for node_id in node_ids}
    graph = {**SCOPE, "nodes": nodes, "edges": [], "adjacency_forward": {}, "adjacency_reverse": {}}
    for node_id in nodes:
        graph["adjacency_forward"][node_id] = []
        graph["adjacency_reverse"][node_id] = []
    for item in edge_pairs:
        edge = item if isinstance(item, dict) else _edge(*item)
        graph["edges"].append(edge)
        graph["adjacency_forward"][edge["source"]].append(edge)
        graph["adjacency_reverse"][edge["target"]].append(edge)
    return graph


def test_bfs_follows_a_linear_graph_in_order_and_preserves_path_evidence():
    graph = _graph(["a", "b", "c"], [("a", "b"), ("b", "c")])

    result = traverse_dependency_graph(graph, "a", direction="forward", max_depth=3, max_results=10)

    assert [(item["node_id"], item["depth"]) for item in result] == [("a", 0), ("b", 1), ("c", 2)]
    assert result[2]["path"][0]["relationship_type"] == "a_to_b"
    assert result[2]["path"][1]["evidence"][0]["description"] == "b references c"


def test_bfs_visits_branching_graph_level_by_level():
    graph = _graph(["a", "b", "c", "d", "e"],
        [("a", "b"), ("a", "c"), ("b", "d"), ("c", "e")])

    result = traverse_dependency_graph(graph, "a", max_depth=3, max_results=10)

    assert [item["node_id"] for item in result] == ["a", "b", "c", "d", "e"]
    assert [item["depth"] for item in result] == [0, 1, 1, 2, 2]


def test_multiple_shortest_paths_to_a_node_are_retained_without_duplicate_visits():
    graph = _graph(["a", "b", "c", "d"],
        [("a", "b"), ("a", "c"), ("b", "d"), ("c", "d")])

    result = traverse_dependency_graph(graph, "a", max_depth=3, max_results=10)
    target = next(item for item in result if item["node_id"] == "d")

    assert [item["node_id"] for item in result].count("d") == 1
    assert target["depth"] == 2
    assert len(target["paths"]) == 2
    assert {path[-1]["evidence"][0]["description"] for path in target["paths"]} == {
        "b references d", "c references d"}


def test_bfs_handles_cycles_without_revisiting_nodes():
    graph = _graph(["a", "b", "c"], [("a", "b"), ("b", "a"), ("b", "c"), ("c", "b")])

    result = traverse_dependency_graph(graph, "a", max_depth=20, max_results=20)

    assert [item["node_id"] for item in result] == ["a", "b", "c"]


def test_reverse_direction_finds_dependents_and_keeps_original_edge_direction():
    graph = _graph(["page", "client", "route"], [("page", "client"), ("client", "route")])

    result = traverse_dependency_graph(graph, "route", direction="reverse", max_depth=3, max_results=10)

    assert [item["node_id"] for item in result] == ["route", "client", "page"]
    assert result[1]["path"][0]["source"] == "client"
    assert result[1]["path"][0]["target"] == "route"
    assert result[1]["path"][0]["traversal_direction"] == "reverse"


def test_maximum_depth_and_result_count_are_respected():
    graph = _graph(["a", "b", "c", "d"], [("a", "b"), ("b", "c"), ("c", "d")])

    depth_limited = traverse_dependency_graph(graph, "a", max_depth=1, max_results=10)
    result_limited = traverse_dependency_graph(graph, "a", max_depth=10, max_results=2)

    assert [item["node_id"] for item in depth_limited] == ["a", "b"]
    assert [item["node_id"] for item in result_limited] == ["a", "b"]


def test_invalid_start_and_empty_graph_return_empty_results():
    graph = _graph(["a"], [])

    assert traverse_dependency_graph(graph, "missing") == []
    assert traverse_dependency_graph({**SCOPE, "nodes": {}, "adjacency_forward": {}, "adjacency_reverse": {}}, "a") == []


def test_bfs_skips_unverified_edges_and_nodes_outside_graph_scope():
    graph = _graph(["a", "b", "outside"], [
        _edge("a", "b", "verified-edge"),
        _edge("b", "outside", "unverified-edge", verified=False),
    ])
    graph["nodes"]["outside"]["commit_sha"] = "another-commit"
    graph["adjacency_forward"]["a"].append({**_edge("a", "outside", "foreign-edge"),
        "repository_id": 10, "project_id": 6, "commit_sha": "another-commit"})

    result = traverse_dependency_graph(graph, "a")

    assert [item["node_id"] for item in result] == ["a", "b"]


def test_invalid_direction_and_limits_raise_clear_errors():
    graph = _graph(["a"], [])
    with pytest.raises(ValueError, match="direction"):
        traverse_dependency_graph(graph, "a", direction="sideways")
    with pytest.raises(ValueError, match="max_depth"):
        traverse_dependency_graph(graph, "a", max_depth=-1)
    with pytest.raises(ValueError, match="max_results"):
        traverse_dependency_graph(graph, "a", max_results=-1)
