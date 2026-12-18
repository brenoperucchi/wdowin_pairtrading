"""Todo nome importado de core.* pelo server.py e pelos módulos de core/ precisa existir no módulo de origem.

Em 18/12/2026 o commit 81a4d8b do upstream importava quatro funções que não estavam no repositório
(is_mt5_symbol_expired e is_continuous_pointing_to_expired de core.mt5_client; get_b3_rollover_carry_events e
build_rollover_adjusted_closes de core.profit_statarb_engine). O server.py do ks4 caiu em loop depois do deploy.
Checagem estática (AST): não importa nada, então roda sem MetaTrader5, numpy ou Wine.
"""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _defined(mod_path: Path) -> set:
    tree = ast.parse(mod_path.read_text(encoding="utf-8"))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            for t in (node.targets if isinstance(node, ast.Assign) else [node.target]):
                for n in ast.walk(t):
                    if isinstance(n, ast.Name):
                        names.add(n.id)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for a in node.names:
                names.add((a.asname or a.name).split(".")[0])
    return names


def test_names_imported_from_core_exist():
    files = [ROOT / "server.py"] + sorted((ROOT / "core").glob("*.py"))
    missing = []
    cache = {}
    for f in files:
        for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if not (isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("core.") and node.level == 0):
                continue
            target = ROOT / (node.module.replace(".", "/") + ".py")
            if not target.exists():
                continue
            defined = cache.setdefault(target, _defined(target))
            for a in node.names:
                if a.name != "*" and a.name not in defined:
                    missing.append(f"{f.relative_to(ROOT)}:{node.lineno} {node.module}.{a.name}")
    assert not missing, "nomes importados que não existem:\n" + "\n".join(missing)
