import re
from pathlib import Path, PurePosixPath

from app.services.paths import repo_relative_path


MAX_EXTRACTED_ITEMS = 500
MAX_IDENTIFIER_CHARS = 256

# Every pattern here runs on untrusted input, so each must stay linear-time.
# The import clause stops at the next import/export keyword for that reason.
IMPORT_RE = re.compile(
    r"""\b(?:import|export)\b((?:(?!\b(?:import|export)\b)[^'";()=])*)"""
    r"""['"]([^'"\n]+)['"]"""
)
FROM_RE = re.compile(r"\bfrom$")
REQUIRE_RE = re.compile(r"""\brequire\(\s*['"]([^'"\n]+)['"]\s*\)""")
DYNAMIC_IMPORT_RE = re.compile(r"""\bimport\(\s*['"]([^'"\n]+)['"]\s*\)""")
CLASS_RE = re.compile(r"\bclass\s+([\w$]+)(?:\s+extends\s+([\w$]+))?")
FUNC_RE = re.compile(r"(\basync\s+)?\bfunction\b\s*(?:\*\s*)?([\w$]+)")
DECLARATION = r"\b(?:const|let|var)\s+([\w$]+)(?:\s*:[^=;\n]{1,200})?\s*=(?!=)"
ARROW_RE = re.compile(DECLARATION + r"\s*(async\b\s*)?(?:\(|[\w$]+\s*=>)")
CONST_RE = re.compile(DECLARATION)
DELIMITER_RE = re.compile(r"""["'`]|//|/\*""")
STRING_END_RES = {
    '"': re.compile(r'\\.|["\n]', re.DOTALL),
    "'": re.compile(r"\\.|['\n]", re.DOTALL),
    "`": re.compile(r"\\.|`", re.DOTALL),
}


def _empty_result(rel_path: str, module_path: str) -> dict:
    return {
        "file": rel_path,
        "module": module_path,
        "imports": [],
        "classes": [],
        "functions": [],
        "variables": [],
        "is_entry_point": False,
    }


def _strip_comments(source: str) -> str:
    """Remove comments in one pass, leaving comment markers inside strings alone."""
    kept = []
    start = position = 0
    has_block_end = True

    while match := DELIMITER_RE.search(source, position):
        token = match.group()
        position = match.end()

        if token in STRING_END_RES:
            while end := STRING_END_RES[token].search(source, position):
                position = end.end()
                if not end.group().startswith("\\"):
                    break
            else:
                break
            continue

        if token == "//":
            end_index = source.find("\n", position)
            end_index = len(source) if end_index < 0 else end_index
        else:
            end_index = source.find("*/", position) if has_block_end else -1
            if end_index < 0:
                has_block_end = False
                continue
            end_index += 2

        kept.append(source[start:match.start()])
        kept.append(" ")
        start = position = end_index

    kept.append(source[start:])
    return "".join(kept)


def _find_bounded(pattern, source: str, limit: int = MAX_EXTRACTED_ITEMS):
    for index, match in enumerate(pattern.finditer(source)):
        if index >= limit:
            break
        yield match


def _extract_imports(source: str) -> list[dict]:
    imports = []

    def add(module: str, import_type: str) -> bool:
        imports.append({"module": module[:512], "name": "*", "type": import_type})
        return len(imports) >= MAX_EXTRACTED_ITEMS

    for match in IMPORT_RE.finditer(source):
        clause = match.group(1).strip()
        # An empty clause is a side-effect import such as: import "./styles.css"
        is_import = FROM_RE.search(clause) or (
            not clause and match.group().startswith("import")
        )
        if is_import and add(match.group(2), "import"):
            return imports

    for pattern, import_type in (
        (REQUIRE_RE, "require"),
        (DYNAMIC_IMPORT_RE, "dynamic_import"),
    ):
        for match in pattern.finditer(source):
            if add(match.group(1), import_type):
                return imports
    return imports


def parse_file(filepath: Path, repo_root: Path) -> dict:
    """Extract a bounded set of JS/TS declarations from a source file."""
    rel_path = repo_relative_path(filepath, repo_root)
    module_path = str(PurePosixPath(rel_path).with_suffix("")).replace("/", ".")

    try:
        source = filepath.read_text(encoding="utf-8-sig", errors="ignore")
    except (OSError, ValueError):
        return _empty_result(rel_path, module_path)
    clean_source = _strip_comments(source)

    classes = []
    for match in _find_bounded(CLASS_RE, clean_source):
        name = match.group(1)[:MAX_IDENTIFIER_CHARS]
        parent = match.group(2)[:MAX_IDENTIFIER_CHARS] if match.group(2) else None
        classes.append({
            "name": name,
            "fqn": f"{module_path}.{name}",
            "bases": [parent] if parent else [],
            "methods": [],
            "decorators": [],
        })

    functions = []
    seen_names = set()
    for pattern, name_group, async_group in ((FUNC_RE, 2, 1), (ARROW_RE, 1, 2)):
        for match in _find_bounded(pattern, clean_source):
            name = match.group(name_group)[:MAX_IDENTIFIER_CHARS]
            if name in seen_names:
                continue
            seen_names.add(name)
            functions.append({
                "name": name,
                "fqn": f"{module_path}.{name}",
                "params": [],
                "calls": [],
                "decorators": [],
                "is_async": match.group(async_group) is not None,
            })
            if len(functions) >= MAX_EXTRACTED_ITEMS:
                break
        if len(functions) >= MAX_EXTRACTED_ITEMS:
            break

    variables = []
    for match in _find_bounded(CONST_RE, clean_source):
        name = match.group(1)[:MAX_IDENTIFIER_CHARS]
        if name not in seen_names:
            seen_names.add(name)
            variables.append({"name": name, "fqn": f"{module_path}.{name}"})

    return {
        "file": rel_path,
        "module": module_path,
        "imports": _extract_imports(clean_source),
        "classes": classes,
        "functions": functions,
        "variables": variables,
        "is_entry_point": filepath.stem in {"index", "main"},
    }
