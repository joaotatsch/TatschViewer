# -*- coding: utf-8 -*-
"""
Blindagem arquitetural permanente (AST) do TatschViewer 2.0:
1. Fronteiras estritas de importação entre camadas (top-level e locais).
2. Teto de tamanho de arquivos de produção (<= 450 linhas; allowlist explícita).
3. Teto de métodos por classe (<= 20 métodos; allowlist explícita).
4. Zero ciclos em imports top-level entre módulos internos e ausência de QObject ocioso em `carregamento/`.
5. Sincronização obrigatória de `TatschViewer.spec` (`HIDDEN_IMPORTS`) e `mypy.ini`.
6. Higiene da raiz (sem scripts/relatórios temporários de auditoria).
"""
from __future__ import annotations

import ast
import configparser
from pathlib import Path
from typing import Dict, Iterator, List, Set, Tuple

ROOT = Path(__file__).resolve().parent.parent
IGNORED_DIRS = frozenset({"tests", "_arquivados", "build", "dist", "testes_geometria", "__pycache__", ".git"})

MAX_FILE_LINES = 450
FILE_LINE_ALLOWLIST = frozenset({"traducoes.py"})

MAX_CLASS_METHODS = 20
CLASS_METHOD_ALLOWLIST = frozenset(
    {
        ("core/memory_cache.py", "MemoryBudgetCache"),
        ("core/viewer_store.py", "ViewerStore"),
    }
)

SPEC_TRACKED_PACKAGES = (
    "core",
    "carregamento",
    "processamento_imagem",
    "exibicao",
    "navegacao",
    "ui",
    "controladores",
)

MYPY_TRACKED_PACKAGES = (
    "core",
    "controladores",
    "navegacao",
    "carregamento",
    "exibicao",
    "ui",
)

MYPY_TRACKED_FILES = (
    "main.py",
    "ajuda.py",
    "anonimizador.py",
    "interface.py",
    "processamento_imagem/mascara_intracraniana.py",
    "processamento_imagem/precheck_dsa.py",
    "processamento_imagem/registro_atlas.py",
    "processamento_imagem/windowing_mr.py",
)


def _iter_prod_py_files() -> Iterator[Path]:
    for p in sorted(ROOT.rglob("*.py")):
        rel = p.relative_to(ROOT)
        if set(rel.parts) & IGNORED_DIRS:
            continue
        yield p


def _rel_posix(p: Path) -> str:
    return p.relative_to(ROOT).as_posix()


def _path_to_module(p: Path) -> str:
    rel = p.relative_to(ROOT)
    parts = list(rel.with_suffix("").parts)
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _is_type_checking_if(node: ast.AST) -> bool:
    if not isinstance(node, ast.If):
        return False
    test = node.test
    if isinstance(test, ast.Name) and test.id == "TYPE_CHECKING":
        return True
    if isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING":
        return True
    return False


def _collect_runtime_imports(tree: ast.AST, *, top_level_only: bool = False) -> List[Tuple[str, str]]:
    """
    Retorna lista de `(modulo_importado, simbolo)` ignorando blocos `if TYPE_CHECKING:`.
    Para `import a.b`, retorna `("a.b", "")`.
    Para `from a.b import c`, retorna `("a.b", "c")`.
    """
    found: List[Tuple[str, str]] = []

    def _visit(node: ast.AST, depth: int) -> None:
        if _is_type_checking_if(node):
            return
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.append((alias.name, ""))
            return
        if isinstance(node, ast.ImportFrom):
            prefix = "." * int(node.level or 0)
            mod = f"{prefix}{node.module or ''}"
            for alias in node.names:
                found.append((mod, alias.name))
            return
        if top_level_only and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            return
        for child in ast.iter_child_nodes(node):
            _visit(child, depth + 1)

    _visit(tree, 0)
    return found


def _matches_forbidden(mod: str, sym: str, forbidden: Set[str]) -> bool:
    for rule in forbidden:
        if mod == rule or mod.startswith(rule + "."):
            return True
        if sym and f"{mod}.{sym}" == rule:
            return True
        if sym and sym == rule:
            return True
    return False


def test_layer_import_boundaries() -> None:
    """Enforce strict architectural layer boundaries across all production modules."""
    layer_rules: Dict[str, Set[str]] = {
        "core": {"ui", "exibicao", "navegacao", "controladores"},
        "carregamento": {"PyQt6.QtWidgets", "ui", "exibicao"},
        "processamento_imagem": {"PyQt6.QtWidgets", "ui", "exibicao"},
        "ui": {"SimpleITK", "pydicom", "processamento_imagem", "vtk", "vtkmodules"},
        "navegacao": {"SimpleITK", "pydicom", "QMessageBox", "QFileDialog", "QInputDialog"},
        "medidas": {"SimpleITK", "pydicom", "QMessageBox", "QFileDialog", "QInputDialog"},
        "controladores": {
            "SimpleITK",
            "pydicom",
            "numpy",
            "vtkmodules.util.numpy_support",
            "vtkmodules.vtkInteractionWidgets",
        },
    }

    violations: List[str] = []
    for p in _iter_prod_py_files():
        rel = p.relative_to(ROOT)
        layer = rel.parts[0] if len(rel.parts) > 1 else ""
        forbidden = layer_rules.get(layer)
        if not forbidden:
            continue
        tree = ast.parse(p.read_text(encoding="utf-8-sig"), filename=str(p))
        for mod, sym in _collect_runtime_imports(tree, top_level_only=False):
            if _matches_forbidden(mod, sym, forbidden):
                target = f"{mod}.{sym}" if sym else mod
                violations.append(f"{rel.as_posix()} importa '{target}' (proibido em '{layer}/')")

    assert not violations, "Violações de fronteira arquitetural detectadas:\n" + "\n".join(violations)


def test_no_unused_qobject_in_pure_carregamento_services() -> None:
    """Serviços puros em `carregamento/` (exceto `threads_*.py`) não devem herdar de `QObject`."""
    violations: List[str] = []
    for p in sorted((ROOT / "carregamento").rglob("*.py")):
        if "__pycache__" in p.parts or p.name.startswith("threads_"):
            continue
        tree = ast.parse(p.read_text(encoding="utf-8-sig"), filename=str(p))
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                for base in node.bases:
                    if isinstance(base, ast.Name) and base.id == "QObject":
                        violations.append(f"{_rel_posix(p)}:{node.name} herda QObject desnecessariamente")
    assert not violations, "\n".join(violations)


def test_production_file_line_ceiling() -> None:
    """Nenhum arquivo de produção (fora da allowlist declarativa) deve exceder 450 linhas."""
    oversized: List[str] = []
    for p in _iter_prod_py_files():
        rel = _rel_posix(p)
        if rel in FILE_LINE_ALLOWLIST:
            continue
        n_lines = len(p.read_text(encoding="utf-8-sig").splitlines())
        if n_lines > MAX_FILE_LINES:
            oversized.append(f"{rel}: {n_lines} linhas (limite {MAX_FILE_LINES})")
    assert not oversized, "Arquivos acima do teto de modularidade:\n" + "\n".join(oversized)


def test_production_class_method_ceiling() -> None:
    """Nenhuma classe de produção (fora da allowlist explícita) deve exceder 20 métodos."""
    oversized: List[str] = []
    for p in _iter_prod_py_files():
        rel = _rel_posix(p)
        tree = ast.parse(p.read_text(encoding="utf-8-sig"), filename=str(p))
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                if (rel, node.name) in CLASS_METHOD_ALLOWLIST:
                    continue
                n_methods = sum(isinstance(x, (ast.FunctionDef, ast.AsyncFunctionDef)) for x in node.body)
                if n_methods > MAX_CLASS_METHODS:
                    oversized.append(f"{rel}::{node.name}: {n_methods} métodos (limite {MAX_CLASS_METHODS})")
    assert not oversized, "Classes acima do teto de métodos:\n" + "\n".join(oversized)


def _resolve_relative_import(current_mod: str, is_pkg_init: bool, raw_mod: str) -> str:
    if not raw_mod.startswith("."):
        return raw_mod
    level = len(raw_mod) - len(raw_mod.lstrip("."))
    tail = raw_mod.lstrip(".")
    parts = current_mod.split(".") if is_pkg_init else current_mod.split(".")[:-1]
    trim = max(0, level - 1)
    base = parts[: len(parts) - trim] if trim else parts
    return ".".join(base + ([tail] if tail else []))


def test_no_circular_top_level_imports() -> None:
    """Garante grafo acíclico (DAG) de imports top-level entre todos os módulos internos de produção."""
    internal_modules: Dict[str, Path] = {}
    for p in _iter_prod_py_files():
        internal_modules[_path_to_module(p)] = p

    graph: Dict[str, Set[str]] = {m: set() for m in internal_modules}
    for mod, p in internal_modules.items():
        tree = ast.parse(p.read_text(encoding="utf-8-sig"), filename=str(p))
        is_init = p.name == "__init__.py"
        for imp_mod, sym in _collect_runtime_imports(tree, top_level_only=True):
            resolved = _resolve_relative_import(mod, is_init, imp_mod)
            candidates = [resolved]
            if sym:
                candidates.append(f"{resolved}.{sym}" if resolved else sym)
            for cand in candidates:
                if cand in internal_modules and cand != mod:
                    graph[mod].add(cand)

    # DFS 3-cores para detectar qualquer ciclo
    state: Dict[str, int] = {}  # 0/ausente=unvisited, 1=visiting, 2=done
    stack: List[str] = []
    cycles: List[str] = []

    def _dfs(u: str) -> None:
        state[u] = 1
        stack.append(u)
        for v in sorted(graph.get(u, ())):
            st = state.get(v, 0)
            if st == 1:
                idx = stack.index(v)
                cycles.append(" -> ".join(stack[idx:] + [v]))
            elif st == 0:
                _dfs(v)
        stack.pop()
        state[u] = 2

    for node in sorted(graph.keys()):
        if state.get(node, 0) == 0:
            _dfs(node)

    assert not cycles, "Ciclos de importação top-level detectados:\n" + "\n".join(cycles)


def test_hidden_imports_in_spec_covers_all_production_modules() -> None:
    """Todo módulo de produção dos pacotes rastreados deve constar em `HIDDEN_IMPORTS` do `TatschViewer.spec`."""
    spec_path = ROOT / "TatschViewer.spec"
    tree = ast.parse(spec_path.read_text(encoding="utf-8"), filename=str(spec_path))
    hidden: Set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "HIDDEN_IMPORTS" for t in node.targets
        ):
            if isinstance(node.value, (ast.List, ast.Tuple)):
                for elt in node.value.elts:
                    if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                        hidden.add(elt.value)

    missing: List[str] = []
    for pkg in SPEC_TRACKED_PACKAGES:
        for p in sorted((ROOT / pkg).rglob("*.py")):
            if "__pycache__" in p.parts:
                continue
            mod = _path_to_module(p)
            if mod not in hidden:
                missing.append(mod)

    assert not missing, (
        "Módulos de produção ausentes em `HIDDEN_IMPORTS` de `TatschViewer.spec`:\n" + "\n".join(missing)
    )


def test_mypy_ini_covers_all_tracked_packages_and_files() -> None:
    """Verifica sincronização de `mypy.ini` cobrindo todos os pacotes/módulos críticos sem entradas órfãs."""
    mypy_path = ROOT / "mypy.ini"
    cp = configparser.ConfigParser()
    cp.read(mypy_path, encoding="utf-8")
    raw_files = cp.get("mypy", "files", fallback="")
    entries = [x.strip() for x in raw_files.split(",") if x.strip()]

    missing_on_disk = [e for e in entries if not (ROOT / e).exists()]
    assert not missing_on_disk, f"Entradas inexistentes em mypy.ini: {missing_on_disk}"

    covered_paths = {(ROOT / e).resolve() for e in entries}

    def _is_covered(p: Path) -> bool:
        rp = p.resolve()
        return rp in covered_paths or any(parent in covered_paths for parent in rp.parents)

    uncovered: List[str] = []
    for pkg in MYPY_TRACKED_PACKAGES:
        for p in sorted((ROOT / pkg).rglob("*.py")):
            if "__pycache__" in p.parts:
                continue
            if not _is_covered(p):
                uncovered.append(_rel_posix(p))

    for rel_f in MYPY_TRACKED_FILES:
        pf = ROOT / rel_f
        if pf.exists() and not _is_covered(pf):
            uncovered.append(rel_f)

    assert not uncovered, "Módulos críticos fora da cobertura de `mypy.ini`:\n" + "\n".join(uncovered)


def test_no_temp_audit_artifacts_in_repo_root() -> None:
    """Garante higiene da raiz do repositório sem scripts/relatórios temporários de auditoria."""
    forbidden_root = ("audit_ast.py", "audit_report.json", "verify_dist.py")
    present = [name for name in forbidden_root if (ROOT / name).exists()]
    assert not present, f"Arquivos temporários encontrados na raiz: {present}"
