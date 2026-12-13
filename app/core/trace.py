"""Trace graph: which element comes from which (R6, C2, C5).

Nodes:
    REQ-001, REQ-001-AC1, UC-01, SC-01, ACT-01, class:LoanService,
    method:LoanService.borrow, component:backend, deploy:web,
    file:src/loan_service.py, test:tests/test_uc01.py::test_uc01_borrow

Edges (from -> to) and who depends on whom:
    covers          UC -> REQ                  the use case depends on the requirement
    realizes        class/SC/ACT -> UC         ... on the use case
    specifies       method -> AC               the method's contract implements the criterion
    part_of         AC -> REQ, method -> class   the part depends on the whole
    in_component    class -> component         the component (and its deployment) depends
                                               on its classes: changed code must be redeployed
    uses            SC -> method               the method must make the scenario's calls
    implemented_in  class/method -> file       the file depends on the class/method
    tested_by       REQ/AC/UC/SC -> test       the test depends on what it verifies
    deployed_as     component -> deploy        the deployment depends on the component

`downstream(x)` follows these dependencies: everything that may need updating
when x changes.

Tests also depend on the code that implements what they verify: `impact()`
adds the tests of everything a changed class, method, file, or scenario comes
from (its use cases, criteria, scenarios, requirements), so a design or code
change re-runs the right tests (steps 16 and 17).
"""

from __future__ import annotations

import json
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from app.core.schemas import DesignModel, RequirementsDoc

EdgeType = Literal[
    "covers",
    "realizes",
    "specifies",
    "part_of",
    "in_component",
    "uses",
    "implemented_in",
    "tested_by",
    "deployed_as",
]
NodeKind = Literal[
    "requirement",
    "criterion",
    "use_case",
    "scenario",
    "activity",
    "class",
    "method",
    "component",
    "deploy",
    "file",
    "test",
    "endpoint",
]

# For each edge type: is the dependent the source ("src") or the target ("dst")?
DEPENDENT_END: dict[str, str] = {
    "covers": "src",
    "realizes": "src",
    "specifies": "src",
    "part_of": "src",
    "in_component": "dst",
    "uses": "dst",
    "implemented_in": "dst",
    "tested_by": "dst",
    "deployed_as": "dst",
}

# Which artefact a node belongs to (used to say what is now stale, R9).
ARTEFACT_OF_KIND: dict[str, str] = {
    "requirement": "requirements",
    "criterion": "requirements",
    "use_case": "design",
    "scenario": "design",
    "activity": "design",
    "class": "design",
    "method": "design",
    "component": "design",
    "endpoint": "design",
    "file": "code",
    "test": "tests",
    "deploy": "deployment",
}

# A change to these means the tests of what they implement must run again ...
IMPLEMENTATION_KINDS = {"class", "method", "file", "scenario", "activity"}
# ... i.e. the tests linked to these (via tested_by).
VERIFIED_KINDS = {"requirement", "criterion", "use_case", "scenario", "endpoint"}

# Kinds derived from requirements + design; rebuild_from recreates them.
DERIVED_KINDS = {
    "requirement",
    "criterion",
    "use_case",
    "scenario",
    "activity",
    "class",
    "method",
    "component",
    "deploy",
    "endpoint",
}
DERIVED_EDGES = {
    "covers",
    "realizes",
    "specifies",
    "part_of",
    "in_component",
    "uses",
    "deployed_as",
}


@dataclass(frozen=True)
class Finding:
    """A coverage gap, e.g. a requirement no use case covers."""

    kind: Literal[
        "requirement_without_use_case",
        "criterion_without_test",
        "use_case_without_scenario_or_test",
        "class_without_use_case",
        "component_without_deployment",
        "test_without_link",
    ]
    element: str
    message: str
    artefact: str  # the artefact that would close the gap (design, tests, ...)


class TraceError(ValueError):
    pass


class TraceGraph:
    def __init__(self) -> None:
        self.nodes: dict[str, dict[str, str]] = {}
        self.edges: set[tuple[str, str, str]] = set()

    # ------------------------------------------------------------ nodes + edges

    def add_node(self, node_id: str, kind: NodeKind, label: str = "") -> None:
        if kind not in ARTEFACT_OF_KIND:
            raise TraceError(f"unknown node kind {kind!r} (use one of {sorted(ARTEFACT_OF_KIND)})")
        self.nodes[node_id] = {"kind": kind, "label": label or node_id}

    def remove_node(self, node_id: str) -> None:
        self.nodes.pop(node_id, None)
        self.edges = {e for e in self.edges if node_id not in (e[0], e[1])}

    def link(self, src: str, dst: str, edge_type: EdgeType) -> None:
        if edge_type not in DEPENDENT_END:
            raise TraceError(
                f"unknown link type {edge_type!r} (use one of {sorted(DEPENDENT_END)})"
            )
        for node_id in (src, dst):
            if node_id not in self.nodes:
                raise TraceError(f"unknown node {node_id!r}; add it first")
        self.edges.add((src, dst, edge_type))

    def unlink(self, src: str, dst: str, edge_type: EdgeType | None = None) -> None:
        self.edges = {
            e
            for e in self.edges
            if not (e[0] == src and e[1] == dst and (edge_type is None or e[2] == edge_type))
        }

    def kind(self, node_id: str) -> str:
        return self.nodes[node_id]["kind"]

    def links_from(self, node_id: str, edge_type: str | None = None) -> list[str]:
        return sorted(e[1] for e in self.edges if e[0] == node_id and edge_type in (None, e[2]))

    def links_to(self, node_id: str, edge_type: str | None = None) -> list[str]:
        return sorted(e[0] for e in self.edges if e[1] == node_id and edge_type in (None, e[2]))

    # ------------------------------------------------------------ dependencies

    def _dependents(self, node_id: str) -> set[str]:
        result = set()
        for src, dst, edge_type in self.edges:
            if DEPENDENT_END[edge_type] == "src" and dst == node_id:
                result.add(src)
            elif DEPENDENT_END[edge_type] == "dst" and src == node_id:
                result.add(dst)
        return result

    def _dependencies(self, node_id: str) -> set[str]:
        result = set()
        for src, dst, edge_type in self.edges:
            if DEPENDENT_END[edge_type] == "src" and src == node_id:
                result.add(dst)
            elif DEPENDENT_END[edge_type] == "dst" and dst == node_id:
                result.add(src)
        return result

    def _walk(self, start: str, step) -> set[str]:
        seen: set[str] = set()
        queue = deque(step(start))
        while queue:
            current = queue.popleft()
            if current in seen or current == start:
                continue
            seen.add(current)
            queue.extend(step(current))
        return seen

    def downstream(self, node_id: str) -> set[str]:
        """Everything that depends on `node_id`, directly or indirectly."""
        return self._walk(node_id, self._dependents)

    def upstream(self, node_id: str) -> set[str]:
        """Everything `node_id` comes from, directly or indirectly."""
        return self._walk(node_id, self._dependencies)

    def impact(self, changed_ids: list[str]) -> dict[str, list[str]]:
        """What may need updating after `changed_ids` changed, grouped by artefact (R9)."""
        affected: set[str] = set()
        for node_id in changed_ids:
            if node_id not in self.nodes:
                raise TraceError(f"unknown node {node_id!r}")
            affected |= self.downstream(node_id)
        affected |= self._tests_of_implementation(set(changed_ids) | affected)
        affected -= set(changed_ids)
        grouped: dict[str, list[str]] = {}
        for node_id in sorted(affected):
            grouped.setdefault(ARTEFACT_OF_KIND[self.kind(node_id)], []).append(node_id)
        return grouped

    def _tests_of_implementation(self, nodes: set[str]) -> set[str]:
        """Tests of what changed code/design implements (see module docstring)."""
        implementation = {n for n in nodes if self.kind(n) in IMPLEMENTATION_KINDS}
        verified: set[str] = set()
        for node_id in implementation:
            verified |= {
                n for n in self.upstream(node_id) | {node_id} if self.kind(n) in VERIFIED_KINDS
            }
        # Tests usually verify a requirement's criteria, not the requirement itself. Found
        # in step 16: a class's use cases led to REQ-002, but not to its tests.
        verified |= {
            c
            for v in verified
            if self.kind(v) == "requirement"
            for c in self.links_to(v, "part_of")
            if self.kind(c) == "criterion"
        }
        return {t for v in verified for t in self.links_from(v, "tested_by")}

    # ------------------------------------------------------------ coverage

    def coverage(self) -> list[Finding]:
        """Gaps in the chain requirement -> design -> test -> deployment."""
        findings: list[Finding] = []

        def of_kind(kind: str) -> list[str]:
            return sorted(n for n, data in self.nodes.items() if data["kind"] == kind)

        for req in of_kind("requirement"):
            if not self.links_to(req, "covers"):
                findings.append(
                    Finding(
                        "requirement_without_use_case",
                        req,
                        f"{req} is not covered by any use case.",
                        "design",
                    )
                )
        for crit in of_kind("criterion"):
            if not self.links_from(crit, "tested_by"):
                findings.append(
                    Finding(
                        "criterion_without_test",
                        crit,
                        f"{crit} has no test.",
                        "tests",
                    )
                )
        for uc in of_kind("use_case"):
            realized_by = [n for n in self.links_to(uc, "realizes") if self.kind(n) == "scenario"]
            if not realized_by and not self.links_from(uc, "tested_by"):
                findings.append(
                    Finding(
                        "use_case_without_scenario_or_test",
                        uc,
                        f"{uc} has neither a scenario nor a test.",
                        "design",
                    )
                )
        for cls in of_kind("class"):
            if not self.links_from(cls, "realizes"):
                findings.append(
                    Finding(
                        "class_without_use_case",
                        cls,
                        f"{cls.removeprefix('class:')} is not linked to any use case.",
                        "design",
                    )
                )
        for component in of_kind("component"):
            if not self.links_from(component, "deployed_as"):
                findings.append(
                    Finding(
                        "component_without_deployment",
                        component,
                        f"Component {component.removeprefix('component:')} runs on no "
                        "deployment node.",
                        "design",
                    )
                )
        for test in of_kind("test"):
            if not self.links_to(test, "tested_by"):
                findings.append(
                    Finding(
                        "test_without_link",
                        test,
                        f"{test.removeprefix('test:')} verifies nothing that still exists "
                        "(was its requirement or use case deleted?).",
                        "tests",
                    )
                )
        return findings

    # ------------------------------------------------------------ rebuild + rename

    def rebuild_from(
        self, requirements: RequirementsDoc | None, design: DesignModel | None
    ) -> None:
        """Recreate everything derived from requirements and design.

        Links to code and tests (implemented_in, tested_by) are kept for elements
        that still exist; links of deleted elements are dropped.
        """
        kept_nodes = {n: d for n, d in self.nodes.items() if d["kind"] not in DERIVED_KINDS}
        kept_edges = {e for e in self.edges if e[2] not in DERIVED_EDGES}
        self.nodes, self.edges = dict(kept_nodes), set()

        if requirements is not None:
            for req in requirements.requirements:
                self.add_node(req.id, "requirement", req.title)
                for crit in req.acceptance_criteria:
                    self.add_node(crit.id, "criterion", crit.text)
                    self.link(crit.id, req.id, "part_of")

        if design is not None:
            self._add_design(design)

        for src, dst, edge_type in kept_edges:
            if src in self.nodes and dst in self.nodes:
                self.edges.add((src, dst, edge_type))

    def set_code_links(self, links: dict[str, tuple[str, int | None]]) -> None:
        """Replace the links to the code: {class:X or method:X.y: (file, line)}. A class
        links to its file (file:src/x.py), a method to its line (file:src/x.py:12)."""
        for node in [n for n, data in self.nodes.items() if data["kind"] == "file"]:
            self.remove_node(node)
        self.edges = {e for e in self.edges if e[2] != "implemented_in"}
        for element, (file, line) in links.items():
            if element not in self.nodes:
                continue
            node = f"file:{file}" if line is None else f"file:{file}:{line}"
            self.add_node(node, "file", file)
            self.link(element, node, "implemented_in")

    def set_test_links(self, tests: dict[str, tuple[str, list[str]]]) -> None:
        """Replace the links to the tests: {test node: (label, the IDs it verifies)}.
        IDs that don't exist are skipped."""
        for node in [n for n, data in self.nodes.items() if data["kind"] == "test"]:
            self.remove_node(node)
        for node, (label, verified) in tests.items():
            self.add_node(node, "test", label)
            for element in verified:
                if element in self.nodes and self.kind(element) in VERIFIED_KINDS:
                    self.link(element, node, "tested_by")

    def _add_design(self, design: DesignModel) -> None:
        def link_if_known(src: str, dst: str, edge_type: EdgeType) -> None:
            # References to unknown elements are reported by diagram_check (step 7),
            # not here: the graph only links what exists.
            if dst in self.nodes:
                self.link(src, dst, edge_type)

        for component in design.components:
            self.add_node(f"component:{component.name}", "component", component.name)
        for node in design.deployment_nodes:
            self.add_node(f"deploy:{node.name}", "deploy", node.name)
            for component in node.runs:
                if f"component:{component}" in self.nodes:
                    self.link(f"component:{component}", f"deploy:{node.name}", "deployed_as")
        for uc in design.use_cases:
            self.add_node(uc.id, "use_case", uc.name)
            for req_id in uc.requirement_ids:
                link_if_known(uc.id, req_id, "covers")
        for cls in design.classes:
            class_id = f"class:{cls.name}"
            self.add_node(class_id, "class", cls.name)
            for uc_id in cls.use_case_ids:
                link_if_known(class_id, uc_id, "realizes")
            if cls.component:
                link_if_known(class_id, f"component:{cls.component}", "in_component")
            for method in cls.methods:
                method_id = f"method:{cls.name}.{method.name}"
                self.add_node(method_id, "method", f"{cls.name}.{method.name}")
                self.link(method_id, class_id, "part_of")
                if method.contract:
                    for crit_id in method.contract.acceptance_criteria:
                        link_if_known(method_id, crit_id, "specifies")
        for scenario in design.scenarios:
            self.add_node(scenario.id, "scenario", scenario.name)
            link_if_known(scenario.id, scenario.use_case_id, "realizes")
            for message in scenario.messages:
                link_if_known(scenario.id, f"method:{message.to}.{message.call}", "uses")
        for activity in design.activities:
            self.add_node(activity.id, "activity", activity.name or activity.id)
            link_if_known(activity.id, activity.use_case_id, "realizes")
        # Step 37: requirement -> use case -> endpoint -> handler (-> code, tests).
        for endpoint in getattr(design, "endpoints", []):
            self.add_node(endpoint.id, "endpoint", endpoint.route)
            for uc_id in endpoint.use_case_ids:
                link_if_known(endpoint.id, uc_id, "realizes")
            link_if_known(endpoint.id, f"method:{endpoint.handler}", "uses")
            link_if_known(endpoint.id, f"component:{endpoint.component}", "in_component")

    def rename_node(self, old: str, new: str) -> None:
        """Rename a node and keep all its links. Renaming `class:A` also renames `method:A.*`."""
        if old not in self.nodes:
            return  # nothing linked yet
        if new in self.nodes:
            raise TraceError(f"can't rename {old} to {new}: {new} already exists")
        renames = {old: new}
        if old.startswith("class:"):
            old_cls, new_cls = old.removeprefix("class:"), new.removeprefix("class:")
            for node_id in self.nodes:
                if node_id.startswith(f"method:{old_cls}."):
                    renames[node_id] = f"method:{new_cls}." + node_id.split(".", 1)[1]
        self.nodes = {renames.get(n, n): d for n, d in self.nodes.items()}
        self.edges = {(renames.get(s, s), renames.get(d, d), t) for s, d, t in self.edges}

    # ------------------------------------------------------------ files

    def to_json(self) -> dict:
        return {
            "nodes": dict(sorted(self.nodes.items())),
            "edges": sorted([list(e) for e in self.edges]),
        }

    @classmethod
    def from_json(cls, data: dict) -> TraceGraph:
        graph = cls()
        graph.nodes = dict(data.get("nodes", {}))
        graph.edges = {tuple(e) for e in data.get("edges", [])}
        return graph

    @classmethod
    def load(cls, path: Path) -> TraceGraph:
        if not path.exists():
            return cls()
        return cls.from_json(json.loads(path.read_text(encoding="utf-8")))

    def save(self, path: Path) -> None:
        from app.core.workspace import write_atomically  # (workspace imports this module)

        write_atomically(path, json.dumps(self.to_json(), indent=1))
