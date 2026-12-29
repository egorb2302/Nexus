from graphlib import CycleError, TopologicalSorter
from itertools import combinations

from pydantic import ValidationError

from .contracts import MAX_BRANCHES, Graph
from .registry import KNOWN_TYPES, REGISTRY, NodeType, Port


class InvalidGraph(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        node_id: str | None = None,
        edge_index: int | None = None,
        path: str | None = None,
    ):
        super().__init__(message)
        self.code = code
        self.node_id = node_id
        self.edge_index = edge_index
        self.path = path


def draft_types(graph: Graph) -> dict[str, NodeType]:
    specs = {}
    for index, node in enumerate(graph.nodes):
        if node.id in specs:
            raise InvalidGraph("duplicate_node", "Node ID must be unique", node.id)
        spec = REGISTRY.get((node.type, node.version))
        if spec is None:
            if node.type not in KNOWN_TYPES:
                raise InvalidGraph("unknown_type", "Unknown node type", node.id)
            raise InvalidGraph("unknown_version", "Unsupported node version", node.id)
        try:
            spec.config.model_validate(node.config)
        except ValidationError as error:
            field = error.errors(include_input=False)[0]["loc"][0]
            path = f"nodes.{index}.config"
            if field in spec.config.model_fields:
                path += f".{field}"
            raise InvalidGraph(
                "invalid_config", "Configuration does not match the node schema", node.id, path=path
            ) from None
        specs[node.id] = spec
    return specs


def resolve_nodes(graph: Graph) -> tuple[dict[str, NodeType], str]:
    specs = draft_types(graph)
    root = None
    for node in graph.nodes:
        if specs[node.id].trigger:
            if root is not None:
                raise InvalidGraph("multiple_triggers", "Only one trigger is allowed", node.id)
            root = node.id
    if root is None:
        raise InvalidGraph("missing_trigger", "A trigger is required")
    return specs, root


def resolve_port(
    specs: dict[str, NodeType], endpoint: str, index: int, *, output: bool
) -> tuple[str, Port]:
    node, name = endpoint.split(".")
    if node not in specs:
        raise InvalidGraph("unknown_node", "Endpoint references an unknown node", node, index)
    ports = specs[node].outputs if output else specs[node].inputs
    for port in ports:
        if port.name == name:
            return node, port
    direction = "output" if output else "input"
    raise InvalidGraph("unknown_port", f"Unknown {direction} port '{name}'", node, index)


def check_structure(
    parents: dict[str, set[str]], links: dict[tuple[str, str], int], root: str
) -> list[str]:
    try:
        stable = {node: sorted(parents[node]) for node in sorted(parents)}
        order = list(TopologicalSorter(stable).static_order())
    except CycleError as error:
        source, target = error.args[1][:2]
        raise InvalidGraph("cycle", "Cycle detected", target, links[source, target]) from None

    ancestors: dict[str, set[str]] = {}
    for node in order:
        ancestors[node] = set(parents[node])
        for parent in parents[node]:
            ancestors[node].update(ancestors[parent])
        if node != root and root not in ancestors[node]:
            raise InvalidGraph("unreachable", "Node is unreachable from the trigger", node)

    for group in combinations(order, MAX_BRANCHES + 1):
        if all(a not in ancestors[b] for a, b in combinations(group, 2)):
            raise InvalidGraph(
                "branch_limit", f"At most {MAX_BRANCHES} parallel branches are allowed", group[-1]
            )
    return order


def validate_graph(graph: Graph) -> list[str]:
    specs, root = resolve_nodes(graph)
    parents: dict[str, set[str]] = {node: set() for node in specs}
    connected: dict[str, set[str]] = {node: set() for node in specs}
    links = {}
    for index, edge in enumerate(graph.edges):
        source, output = resolve_port(specs, edge.source, index, output=True)
        target, port = resolve_port(specs, edge.target, index, output=False)
        if output.payload is not port.payload:
            raise InvalidGraph(
                "incompatible_type",
                f"{edge.target} expects {port.payload.__name__}, "
                f"but {edge.source} provides {output.payload.__name__}",
                target,
                index,
                f"edges.{index}.to",
            )
        if port.name in connected[target]:
            raise InvalidGraph(
                "duplicate_input", f"{edge.target} is already connected", target, index
            )
        if specs[target].exactly_one_input and connected[target]:
            raise InvalidGraph("exclusive_inputs", "Choose exactly one input", target, index)
        connected[target].add(port.name)
        parents[target].add(source)
        links[source, target] = index

    order = check_structure(parents, links, root)
    for node, spec in specs.items():
        if spec.exactly_one_input and connected[node]:
            continue
        for required in spec.inputs:
            if required.name not in connected[node]:
                raise InvalidGraph("missing_input", f"Missing input '{required.name}'", node)
    return order
