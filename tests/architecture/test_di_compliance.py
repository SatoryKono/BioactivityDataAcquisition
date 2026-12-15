# pyright: reportArgumentType=false
# pyright: reportAttributeAccessIssue=false
# pyright: reportCallIssue=false
# pyright: reportIndexIssue=false
# pyright: reportMissingTypeArgument=false
# pyright: reportGeneralTypeIssues=false
# pyright: reportOptionalMemberAccess=false
# pyright: reportOperatorIssue=false
# pyright: reportAbstractUsage=false
# PD5 test mock/fixture surface â€” product NewTypes/Ports stay strict (#6997+#6998+#6999+#7000).
"""Architecture tests: Dependency Injection compliance.

REQ-ARCH-001: Application layer MUST NOT instantiate infrastructure.
REQ-ARCH-001: Factory classes MUST be in composition layer only.
REQ-ARCH-001: Dependencies MUST be injected through constructors.

See CLAUDE.md Ã‚Â§2.2 and Ã‚Â§11 Anti-Patterns.
REQ-STACK-001: composition-root DI wiring.
"""

from __future__ import annotations

import ast
import re
from collections import deque
from collections.abc import Iterator
from pathlib import Path

import pytest

pytestmark = pytest.mark.architecture

# Paths relative to project root
APPLICATION_DIR = Path("src/bioetl/application")
COMPOSITION_DIR = Path("src/bioetl/composition")
INFRASTRUCTURE_DIR = Path("src/bioetl/infrastructure")
DOMAIN_DIR = Path("src/bioetl/domain")

# Forbidden class names for instantiation in application layer.
# These are INFRASTRUCTURE classes that MUST be injected, not created.
# NOTE: Transformer classes are allowed in application since they are
# application-layer components, not infrastructure.
FORBIDDEN_INSTANTIATION_CLASSES: set[str] = {
    # Adapters (infrastructure - injected via DataSourcePort)
    "ChemblAdapter",
    "ChemblClient",
    "PubChemAdapter",
    "PubChemClient",
    "UniProtAdapter",
    "UniProtClient",
    "PubMedAdapter",
    "PubMedClient",
    # Storage adapters (infrastructure - injected via narrow storage ports)
    "LocalStorageBundle",
    "BronzeWriter",
    "SilverWriter",
    "GoldWriter",
    # HTTP clients (infrastructure concern)
    "UnifiedHTTPClient",
    # Lock/Checkpoint adapters (infrastructure)
    "MemoryLock",
    "LocalCheckpointAdapter",
    "LocalQuarantineAdapter",
}

# Forbidden attribute-based instantiations (e.g., httpx.AsyncClient())
FORBIDDEN_ATTRIBUTE_INSTANTIATIONS: set[tuple[str, str]] = {
    ("httpx", "AsyncClient"),
    ("httpx", "Client"),
}


def _get_base_path(relative_path: Path) -> Path:
    """Resolve path - works from project root or tests directory."""
    if relative_path.exists():
        return relative_path
    # Try from tests directory context
    return Path(__file__).parent.parent.parent / relative_path


def _parse_python_file(py_file: Path) -> tuple[str, ast.AST] | None:
    content = py_file.read_text(encoding="utf-8")
    try:
        return content, ast.parse(content)
    except SyntaxError:
        return None


def _relative_to_application(py_file: Path) -> Path:
    return py_file.relative_to(_get_base_path(APPLICATION_DIR))


def _relative_to_src(src_dir: Path, py_file: Path) -> Path:
    return py_file.relative_to(src_dir)


def _files_for_layers(src_dir: Path, layers: list[str]) -> list[Path]:
    files: list[Path] = []
    for layer in layers:
        layer_path = src_dir / "bioetl" / layer
        if not layer_path.exists():
            continue
        files.extend(layer_path.rglob("*.py"))
    return files


def _iter_parsed_files(files: list[Path]) -> list[tuple[Path, str, ast.AST]]:
    parsed_files: list[tuple[Path, str, ast.AST]] = []
    for py_file in files:
        parsed = _parse_python_file(py_file)
        if parsed is None:
            continue
        content, tree = parsed
        parsed_files.append((py_file, content, tree))
    return parsed_files


def _type_checking_line_numbers(lines: list[str]) -> set[int]:
    active_numbers: set[int] = set()
    in_type_checking = False
    for index, line in enumerate(lines, 1):
        stripped = line.strip()
        if "if TYPE_CHECKING:" in line:
            in_type_checking = True
            active_numbers.add(index)
            continue
        if in_type_checking and stripped and not line.startswith((" ", "\t")):
            in_type_checking = False
        if in_type_checking:
            active_numbers.add(index)
    return active_numbers


def _internal_creation_violations(
    application_python_files: list[Path],
    internal_creation_patterns: list[tuple[str, str]],
) -> list[str]:
    violations: list[str] = []
    for py_file, content, tree in _iter_parsed_files(application_python_files):
        for class_name, lineno, init_lines in _class_init_segments(content, tree):
            for desc in _matching_creation_descriptions(
                init_lines, internal_creation_patterns
            ):
                violations.append(
                    f"{_relative_to_application(py_file)}:{lineno} - "
                    f"{class_name}.__init__: {desc}"
                )
    return violations


def _httpx_import_violations(application_python_files: list[Path]) -> list[str]:
    violations: list[str] = []
    for py_file in application_python_files:
        lines = py_file.read_text(encoding="utf-8").splitlines()
        type_checking_lines = _type_checking_line_numbers(lines)
        for i, line in enumerate(lines, 1):
            stripped = line.strip()
            if i in type_checking_lines:
                continue
            if "import httpx" in stripped or "from httpx" in stripped:
                if not stripped.startswith('"""') and not stripped.startswith("#"):
                    violations.append(
                        f"{_relative_to_application(py_file)}:{i}: {stripped}"
                    )
    return violations


def _source_python_files(src: Path) -> list[Path]:
    return [
        py_file for py_file in src.rglob("*.py") if "composition" not in str(py_file)
    ]


def _composition_module_imports(composition_path: Path) -> dict[str, set[str]]:
    """Direct import-time graph; omit deferred and TYPE_CHECKING imports.

    Module identities use POSIX relative paths on every platform. This is a
    structural import-time check, not a proof about dynamic plugin imports.
    """
    files = {
        "bioetl.composition."
        + p.relative_to(composition_path)
        .with_suffix("")
        .as_posix()
        .replace("/", ".")
        .removesuffix(".__init__"): p
        for p in composition_path.rglob("*.py")
    }
    graph: dict[str, set[str]] = {name: set() for name in files}
    for name, path in files.items():
        package = name if path.name == "__init__.py" else name.rpartition(".")[0]
        pending = list(ast.parse(path.read_text(encoding="utf-8")).body)
        while pending:
            node = pending.pop()
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if isinstance(node, ast.If) and (
                (isinstance(node.test, ast.Name) and node.test.id == "TYPE_CHECKING")
                or (
                    isinstance(node.test, ast.Attribute)
                    and node.test.attr == "TYPE_CHECKING"
                )
            ):
                pending.extend(node.orelse)
                continue
            if isinstance(node, ast.Import):
                targets = {alias.name for alias in node.names}
            elif isinstance(node, ast.ImportFrom):
                base = node.module or ""
                if node.level:
                    prefix = package.split(".")[
                        : len(package.split(".")) - node.level + 1
                    ]
                    base = ".".join([*prefix, *([base] if base else [])])
                targets = {base, *(base + "." + alias.name for alias in node.names)}
                if path.name == "__init__.py" and base == name:
                    # `from . import child` loads child, not this package again.
                    targets.discard(base)
            else:
                pending.extend(ast.iter_child_nodes(node))
                continue
            graph[name].update(target for target in targets if target in files)
    return graph


def _simple_composition_cycles(module_imports: dict[str, set[str]]) -> list[str]:
    """Return cyclic strongly connected components, including self-loops."""
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    active: set[str] = set()
    cycles: list[str] = []

    def visit(node: str) -> None:
        index[node] = low[node] = len(index)
        stack.append(node)
        active.add(node)
        for target in sorted(module_imports.get(node, set())):
            if target not in module_imports:
                continue
            if target not in index:
                visit(target)
                low[node] = min(low[node], low[target])
            elif target in active:
                low[node] = min(low[node], index[target])
        if low[node] == index[node]:
            component: list[str] = []
            while True:
                member = stack.pop()
                active.remove(member)
                component.append(member)
                if member == node:
                    break
            if len(component) > 1 or node in module_imports.get(node, set()):
                cycles.append(" <-> ".join(sorted(component)))

    for node in sorted(module_imports):
        if node not in index:
            visit(node)
    return sorted(cycles)


_ALLOWED_COMPOSITION_CYCLES: frozenset[str] = frozenset()


@pytest.mark.parametrize(
    ("graph", "expected"),
    [
        ({"a": {"b"}, "b": {"c"}, "c": {"a"}}, ["a <-> b <-> c"]),
        ({"a": {"b"}, "b": {"c"}, "c": set()}, []),
        ({"a": {"a"}}, ["a"]),
        ({"a": {"b"}, "b": {"a"}, "c": set()}, ["a <-> b"]),
    ],
)
def test_composition_cycle_components(
    graph: dict[str, set[str]], expected: list[str]
) -> None:
    assert _simple_composition_cycles(graph) == expected


def test_composition_graph_excludes_type_only_and_deferred_imports(
    tmp_path: Path,
) -> None:
    (tmp_path / "a.py").write_text(
        "from typing import TYPE_CHECKING\n"
        "if TYPE_CHECKING:\n    from . import b\n"
        "def later():\n    from . import c\n"
        "from . import d\n",
        encoding="utf-8",
    )
    for name in ("b", "c", "d"):
        (tmp_path / f"{name}.py").write_text("", encoding="utf-8")
    assert _composition_module_imports(tmp_path)["bioetl.composition.a"] == {
        "bioetl.composition.d"
    }


def test_composition_package_child_import_is_not_a_self_loop(tmp_path: Path) -> None:
    (tmp_path / "__init__.py").write_text("from . import child\n", encoding="utf-8")
    (tmp_path / "child.py").write_text("", encoding="utf-8")
    assert _simple_composition_cycles(_composition_module_imports(tmp_path)) == []


def _iter_class_definitions(tree: ast.AST) -> Iterator[ast.ClassDef]:
    """Yield class statements in ast.walk order without traversing expressions."""
    pending = deque([tree])
    while pending:
        node = pending.popleft()
        if isinstance(node, ast.ClassDef):
            yield node
        # Exception handlers and match cases also contain statement lists.
        pending.extend(
            child
            for child in ast.iter_child_nodes(node)
            if isinstance(child, (ast.stmt, ast.ExceptHandler, ast.match_case))
        )


def test_class_scan_preserves_nested_definitions_and_breadth_first_order() -> None:
    tree = ast.parse(
        "async def outer():\n"
        "    try:\n        pass\n"
        "    except Exception:\n        class HandlerFactory: pass\n"
        "    match value:\n"
        "        case 1:\n"
        "            class CaseFactory:\n                class NestedFactory: pass\n"
        "    class LocalFactory: pass\n"
        "class TopFactory: pass\n"
    )
    expected = [node for node in ast.walk(tree) if isinstance(node, ast.ClassDef)]
    assert list(_iter_class_definitions(tree)) == expected


def _class_init_segments(
    content: str,
    tree: ast.AST,
) -> list[tuple[str, int, str]]:
    segments: list[tuple[str, int, str]] = []
    for node in _iter_class_definitions(tree):
        for item in node.body:
            if not isinstance(item, ast.FunctionDef) or item.name != "__init__":
                continue
            init_lines = ast.get_source_segment(content, item)
            if not init_lines:
                continue
            segments.append((node.name, item.lineno, init_lines))
    return segments


def _matching_creation_descriptions(
    init_lines: str,
    internal_creation_patterns: list[tuple[str, str]],
) -> list[str]:
    return [
        desc
        for pattern, desc in internal_creation_patterns
        if re.search(pattern, init_lines)
    ]


def _domain_infrastructure_import_violations(src_dir: Path) -> list[str]:
    domain_path = src_dir / "bioetl" / "domain"
    violations: list[str] = []
    for py_file in domain_path.rglob("*.py"):
        lines = py_file.read_text(encoding="utf-8").splitlines()
        type_checking_lines = _type_checking_line_numbers(lines)
        violations.extend(
            f"{py_file.relative_to(src_dir)}:{i}: {line.strip()}"
            for i, line in enumerate(lines, 1)
            if i not in type_checking_lines
            and (
                "from bioetl.infrastructure" in line
                or "import bioetl.infrastructure" in line
            )
        )
    return violations


class InstantiationFinder(ast.NodeVisitor):
    """AST visitor to find forbidden instantiation calls."""

    def __init__(
        self,
        forbidden_classes: set[str],
        forbidden_attrs: set[tuple[str, str]],
    ) -> None:
        self.forbidden_classes = forbidden_classes
        self.forbidden_attrs = forbidden_attrs
        self.violations: list[tuple[int, str]] = []

    def visit_Call(self, node: ast.Call) -> None:
        """Visit function/constructor calls."""
        # Case 1: Direct class instantiation - ClassName()
        if isinstance(node.func, ast.Name):
            if node.func.id in self.forbidden_classes:
                self.violations.append((node.lineno, node.func.id))

        # Case 2: Attribute-based instantiation - module.ClassName()
        elif isinstance(node.func, ast.Attribute):
            if isinstance(node.func.value, ast.Name):
                module_name = node.func.value.id
                class_name = node.func.attr
                if (module_name, class_name) in self.forbidden_attrs:
                    self.violations.append((node.lineno, f"{module_name}.{class_name}"))

        self.generic_visit(node)


class TestDICompliance:
    """Tests ensuring Dependency Injection rules are followed."""

    @pytest.fixture
    def application_python_files(self) -> list[Path]:
        """Get all Python files in application directory."""
        base = _get_base_path(APPLICATION_DIR)
        if not base.exists():
            pytest.skip("Application layer not found")
        return list(base.rglob("*.py"))

    @pytest.fixture
    def all_source_files(self) -> list[Path]:
        """Get all Python source files excluding tests and composition."""
        src = _get_base_path(Path("src/bioetl"))
        if not src.exists():
            pytest.skip("Source directory not found")
        return _source_python_files(src)

    def test_no_direct_instantiation_in_application(
        self, application_python_files: list[Path]
    ) -> None:
        """Application layer MUST NOT instantiate infrastructure directly.

        REQ-ARCH-001: All dependencies must be injected through constructors.
        Infrastructure classes should be created in composition layer only.

        This test uses AST analysis to find actual instantiation calls,
        not class definitions or type hints.

        See CLAUDE.md Ã‚Â§2.2 Dependency Injection and Ã‚Â§11 Anti-Patterns.
        """
        violations = []
        for py_file, _content, tree in _iter_parsed_files(application_python_files):
            finder = InstantiationFinder(
                FORBIDDEN_INSTANTIATION_CLASSES,
                FORBIDDEN_ATTRIBUTE_INSTANTIATIONS,
            )
            finder.visit(tree)

            for lineno, class_name in finder.violations:
                violations.append(
                    f"{_relative_to_application(py_file)}:{lineno}: {class_name}()"
                )

        assert not violations, (
            "DI violations: Application layer must not instantiate "
            "infrastructure directly.\n"
            "Move instantiation to composition layer (factories/bootstrap).\n\n"
            "Violations found:\n"
            + "\n".join(f"  - {v}" for v in violations)
            + "\n\nSee CLAUDE.md Ã‚Â§2.2 and Ã‚Â§11 for details."
        )

    def test_factories_only_in_composition(self, src_dir: Path) -> None:
        """Factory classes MUST be in composition layer only.

        REQ-ARCH-001: All Factory classes should live in composition/.
        This ensures a single composition root for dependency assembly.
        """
        violations = []
        forbidden_layers = ["application", "infrastructure", "domain", "interfaces"]
        for py_file, _content, tree in _iter_parsed_files(
            _files_for_layers(src_dir, forbidden_layers)
        ):
            for node in _iter_class_definitions(tree):
                if node.name.endswith("Factory"):
                    violations.append(
                        f"{_relative_to_src(src_dir, py_file)}:{node.lineno} - "
                        f"class {node.name}"
                    )

        assert not violations, (
            "Factory classes must be in composition layer only.\n"
            "Found factories in forbidden layers:\n"
            + "\n".join(f"  - {v}" for v in violations)
            + "\n\nMove these to src/bioetl/composition/factories/"
        )

    def test_no_self_instantiation_of_dependencies(
        self, application_python_files: list[Path]
    ) -> None:
        """Classes should not create their own dependencies internally.

        REQ-ARCH-001: Dependencies must be passed in __init__, not created.
        Anti-pattern: self._client = SomeClient() inside __init__.
        """
        violations = []
        internal_creation_patterns = [
            (r"self\._\w+\s*=\s*(?!Batch)\w+Adapter\(", "Adapter creation in __init__"),
            (r"self\._\w+\s*=\s*(?!Unified)\w+Client\(", "Client creation in __init__"),
            (
                r"self\._\w+\s*=\s*(Bronze|Silver|Gold|Delta)Writer\(",
                "Storage writer creation in __init__",
            ),
            (r"httpx\.(Async)?Client\(\)", "httpx client creation"),
        ]
        violations = _internal_creation_violations(
            application_python_files,
            internal_creation_patterns,
        )

        assert not violations, (
            "Dependencies should be injected, not created internally.\n"
            "Found self-instantiation patterns:\n"
            + "\n".join(f"  - {v}" for v in violations)
            + "\n\nRefactor to accept dependencies as constructor parameters."
        )

    def test_no_httpx_client_in_application(
        self, application_python_files: list[Path]
    ) -> None:
        """Application layer must not import httpx directly.

        REQ-ARCH-001: HTTP clients are infrastructure concern.
        Application should use DataSourcePort, not httpx.
        """
        violations = _httpx_import_violations(application_python_files)

        assert not violations, (
            "Application layer must not import httpx directly.\n"
            "Use DataSourcePort abstraction instead.\n\n"
            "Violations:\n" + "\n".join(f"  - {v}" for v in violations)
        )


class TestCompositionRootIntegrity:
    """Tests ensuring composition root is the only assembly point."""

    def test_bootstrap_imports_from_factories(self, src_dir: Path) -> None:
        """bootstrap_pipeline_runner() should use factories, not direct instantiation.

        Composition root (bootstrap_pipeline_runner) should delegate creation to factories
        rather than having inline instantiation of complex objects.

        Note: bootstrap_pipeline_runner() is now defined in composition/bootstrap/runtime/pipeline.py
        as part of the CLI/runtime split (see CLAUDE.md Ã‚Â§2.1).
        """
        # bootstrap_pipeline_runner is now in composition/bootstrap/runtime/pipeline.py
        bootstrap_file = (
            src_dir / "bioetl" / "composition" / "bootstrap" / "runtime" / "pipeline.py"
        )
        if not bootstrap_file.exists():
            pytest.skip("bootstrap/runtime/pipeline.py not found")

        content = bootstrap_file.read_text(encoding="utf-8")

        phase_file = bootstrap_file.with_name("pipeline_bootstrap_phases.py")
        phase_content = (
            phase_file.read_text(encoding="utf-8") if phase_file.exists() else ""
        )

        # Check that bootstrap delegates object creation through the runtime phase
        # seam, where factory imports are kept lazy to avoid import-time startup cost.
        expected_patterns = [
            r"from.*factories.*import",  # Direct factory import fallback
            r"Factory\(",  # Direct factory instance fallback
            r"pipeline_bootstrap_phases",  # Delegates to the phase seam
        ]

        has_factory_usage = any(
            re.search(pattern, content) for pattern in expected_patterns
        )
        # Factory registration binds the registry owner directly in the phase seam
        # (the ``_pipeline_bootstrap_lazy_dependencies`` shim was removed in #10595).
        phase_has_factory_usage = "bioetl.composition.factories" in phase_content

        assert has_factory_usage and phase_has_factory_usage, (
            "bootstrap_pipeline_runner() should delegate to factories for object creation.\n"
            "Expected direct factory usage or phase-helper factory delegation, found none."
        )

    def test_factories_exist_in_composition(self, src_dir: Path) -> None:
        """Verify factories directory exists with proper factories.

        REQ-ARCH-001: Composition layer must have factories for DI.
        """
        factories_dir = src_dir / "bioetl" / "composition" / "factories"
        assert factories_dir.exists(), (
            "factories/ directory not found in composition layer."
        )
        assert factories_dir.is_dir(), "factories should be a directory (package)"

        # Check for factory files
        factory_files = list(factories_dir.glob("*_factory.py"))
        assert len(factory_files) >= 1, (
            "Expected at least one *_factory.py file in composition/factories/"
        )

    def test_no_circular_dependencies_in_composition(self, src_dir: Path) -> None:
        """Composition layer should not import from itself circularly.

        Factories should not depend on each other in ways that create cycles.
        """
        composition_path = src_dir / "bioetl" / "composition"
        if not composition_path.exists():
            pytest.skip("Composition layer not found")

        module_imports = _composition_module_imports(composition_path)
        cycles = _simple_composition_cycles(module_imports)
        unexpected_cycles = sorted(set(cycles) - _ALLOWED_COMPOSITION_CYCLES)
        assert not unexpected_cycles, (
            "Composition layer introduced unexpected circular imports.\n"
            "Allowed compatibility cycles:\n"
            + "\n".join(f"  - {cycle}" for cycle in sorted(_ALLOWED_COMPOSITION_CYCLES))
            + "\nUnexpected cycles:\n"
            + "\n".join(f"  - {cycle}" for cycle in unexpected_cycles)
        )

    def test_workflow_services_do_not_depend_on_service_facade(
        self,
        src_dir: Path,
    ) -> None:
        """Workflow assembly must not depend back on the aggregate service facade."""
        workflow_services = (
            src_dir
            / "bioetl"
            / "composition"
            / "factories"
            / "services"
            / "workflow_services.py"
        )
        content = workflow_services.read_text(encoding="utf-8")

        assert "bioetl.composition._services" not in content
        assert "from bioetl.composition import _services" not in content
        assert "pipeline_runner_service_factory" in content


class TestInfrastructureIsolation:
    """Tests ensuring infrastructure doesn't leak into other layers."""

    def test_no_infrastructure_imports_in_domain(self, src_dir: Path) -> None:
        """Domain layer MUST NOT import from infrastructure.

        REQ-ARCH-001: Domain is pure business logic without I/O.
        """
        domain_path = src_dir / "bioetl" / "domain"
        if not domain_path.exists():
            pytest.skip("Domain layer not found")

        violations = _domain_infrastructure_import_violations(src_dir)

        assert not violations, (
            "Domain layer must not import from infrastructure.\n"
            "Violations:\n" + "\n".join(f"  - {v}" for v in violations)
        )

    def test_adapters_implement_ports(self, src_dir: Path) -> None:
        """Infrastructure adapters should implement domain ports.

        REQ-ARCH-001: Adapters implement port interfaces.
        """
        adapters_path = src_dir / "bioetl" / "infrastructure" / "adapters"
        if not adapters_path.exists():
            pytest.skip("Infrastructure adapters not found")

        # Check that adapter files reference domain.ports
        adapter_references_port = False

        for py_file in adapters_path.rglob("*.py"):
            if py_file.name.startswith("_"):
                continue

            content = py_file.read_text(encoding="utf-8")

            if "bioetl.domain.ports" in content or "domain.ports" in content:
                adapter_references_port = True
                break

        assert adapter_references_port, (
            "Infrastructure adapters should import and implement domain ports.\n"
            "No port references found in adapters."
        )
