import posixpath
from pathlib import PurePosixPath


JS_SUFFIXES = (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".mts", ".cts")
# TypeScript sources may import "./file.js" when the file on disk is "./file.ts".
JS_TO_TS_SUFFIXES = {
    ".js": (".ts", ".tsx"),
    ".jsx": (".tsx",),
    ".mjs": (".mts",),
    ".cjs": (".cts",),
}
ALIAS_PREFIXES = ("@/", "~/")


class ImportResolver:
    """Match import statements to files that exist in the analyzed repository."""

    def __init__(self, file_infos: list[dict]) -> None:
        self._files = {info["file"] for info in file_infos}
        self._python_modules: dict[str, str] = {}
        for info in file_infos:
            if not info["file"].endswith(".py"):
                continue
            module = info["module"]
            self._python_modules[module] = info["file"]
            if module.endswith(".__init__"):
                self._python_modules[module.removesuffix(".__init__")] = info["file"]

    def resolve_file(self, source_file: str, imported: dict) -> str | None:
        """Return the repository file an import points to, if there is one."""
        if source_file.endswith(JS_SUFFIXES):
            return self._resolve_js(source_file, imported["module"])
        return self._resolve_python(imported)

    def external_package(self, source_file: str, imported: dict) -> str | None:
        """Return the package name of an import that is not in the repository."""
        module = imported["module"]
        if not source_file.endswith(JS_SUFFIXES):
            if imported.get("relative"):
                return None
            return module.split(".")[0][:256] or None

        if module.startswith((".", "/", "#", *ALIAS_PREFIXES)):
            return None
        parts = module.split("/")
        if "://" in module:
            return parts[2][:256] or None
        if module.startswith("@"):
            return "/".join(parts[:2])[:256] if len(parts) > 1 else None
        return parts[0][:256] or None

    def _resolve_python(self, imported: dict) -> str | None:
        module = imported["module"]
        candidates = [module] if module else []
        if imported["type"] == "from_import":
            # "from package import module" points at package/module.py.
            candidates.insert(0, ".".join(filter(None, (module, imported["name"]))))
        if not imported.get("relative"):
            candidates += [f"src.{candidate}" for candidate in candidates]
            parts = module.split(".")
            candidates += [".".join(parts[:end]) for end in range(len(parts) - 1, 0, -1)]

        for candidate in candidates:
            if candidate in self._python_modules:
                return self._python_modules[candidate]
        return None

    def _resolve_js(self, source_file: str, module: str) -> str | None:
        module = module.split("?")[0]
        if module.startswith("."):
            bases = [posixpath.join(posixpath.dirname(source_file), module)]
        elif module.startswith(ALIAS_PREFIXES):
            bases = [f"src/{module[2:]}", module[2:]]
        else:
            return None

        for base in bases:
            base = posixpath.normpath(base)
            stem, suffix = posixpath.splitext(base)
            candidates = [base]
            candidates += [stem + other for other in JS_TO_TS_SUFFIXES.get(suffix, ())]
            candidates += [base + other for other in JS_SUFFIXES]
            candidates += [str(PurePosixPath(base, f"index{other}")) for other in JS_SUFFIXES]
            for candidate in candidates:
                if candidate in self._files:
                    return candidate
        return None
