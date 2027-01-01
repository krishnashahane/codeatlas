import io
import os
import stat
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from app import main
from app.services import js_parser, python_parser, repo_loader
from app.services.analyzer import analyze


def write_files(root: Path, files: dict[str, str | bytes]) -> None:
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode())


def analyze_files(files: dict[str, str | bytes]):
    with tempfile.TemporaryDirectory() as tmp:
        write_files(Path(tmp), files)
        return analyze(Path(tmp))


def dependency_edges(result) -> set[tuple[str, str]]:
    return {(edge.source, edge.target) for edge in result.dependency_graph.edges}


def knowledge_edges(result) -> set[tuple[str, str, str]]:
    return {(e.source, e.target, e.type) for e in result.knowledge_graph.edges}


class AnalyzerTests(unittest.TestCase):
    def test_repository_behind_a_symlinked_directory_is_analyzed(self):
        # macOS temporary directories are always reached through a symlink.
        with tempfile.TemporaryDirectory() as tmp:
            real = Path(tmp) / "real"
            write_files(real, {"main.py": "x = 1"})
            link = Path(tmp) / "link"
            link.symlink_to(real, target_is_directory=True)
            self.assertEqual(analyze(link).summary["file_count"], 1)

    def test_javascript_imports_resolve_to_files(self):
        result = analyze_files({
            "src/App.jsx": (
                "import { a } from './api';\n"
                "import Card from '@/components/Card';\n"
                "import './missing.css';\n"
                "import y from '@scope/pkg/deep';\n"
                "import merge from 'lodash.merge';\n"
                "export * from '../shared/types.js';\n"
            ),
            "src/api.js": "export const a = 1;",
            "src/components/Card/index.tsx": "export default function Card() {}",
            "shared/types.ts": "export type A = string;",
        })
        self.assertEqual(dependency_edges(result), {
            ("src/App.jsx", "src/api.js"),
            ("src/App.jsx", "src/components/Card/index.tsx"),
            ("src/App.jsx", "shared/types.ts"),
            ("src/App.jsx", "pkg:@scope/pkg"),
            ("src/App.jsx", "pkg:lodash.merge"),
        })
        architecture = {(e.source, e.target) for e in result.architecture_map.edges}
        self.assertIn(("src", "shared"), architecture)

    def test_python_imports_resolve_to_files(self):
        result = analyze_files({
            "app/__init__.py": "",
            "app/store.py": "x = 1",
            "app/sub/__init__.py": "",
            "app/sub/view.py": "from .. import store\nfrom . import missing",
            "app/main.py": "import os\nfrom app import store\nfrom . import store as s",
        })
        self.assertEqual(dependency_edges(result), {
            ("app/sub/view.py", "app/store.py"),
            ("app/sub/view.py", "app/sub/__init__.py"),
            ("app/main.py", "app/store.py"),
            ("app/main.py", "pkg:os"),
        })

    def test_large_non_source_files_do_not_mark_the_result_truncated(self):
        result = analyze_files({"main.py": "x = 1", "photo.png": b"0" * (3 << 20)})
        self.assertFalse(result.summary["truncated"])

    def test_calls_prefer_the_same_file_and_skip_ambiguous_names(self):
        result = analyze_files({
            "a.py": "def helper(): pass\ndef run(): helper()",
            "b.py": "def helper(): pass",
            "c.py": "def other(): helper()",
            "d.py": "import models\nclass Child(models.Base): pass",
            "models.py": "class Base: pass",
        })
        edges = knowledge_edges(result)
        self.assertIn(("a.run", "a.helper", "calls"), edges)
        self.assertFalse([e for e in edges if e[0] == "c.other"])
        self.assertIn(("d.Child", "models.Base", "inherits"), edges)


class ParserTests(unittest.TestCase):
    def parse(self, parser, name: str, source: str | bytes) -> dict:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_files(root, {name: source})
            return parser.parse_file(root / name, root)

    def test_python_byte_order_mark_and_annotated_variables(self):
        parsed = self.parse(python_parser, "a.py", b"\xef\xbb\xbflimit: int = 1")
        self.assertEqual([v["name"] for v in parsed["variables"]], ["limit"])

    def test_deeply_nested_python_does_not_fail(self):
        for source in ("(" * 5000, "-" * 200_000 + "1"):
            self.assertEqual(self.parse(python_parser, "a.py", source)["functions"], [])

    def test_comment_markers_inside_strings_are_kept(self):
        parsed = self.parse(
            js_parser,
            "a.js",
            'const url = "https://x.y"; const glob = "src/**/*.js";\n'
            "function kept() {}\n"
            "// function removed() {}\n"
            "/* function gone() {} */\n"
            "const load = async (id) => id;\n"
            "const View: React.FC = () => null;\n",
        )
        self.assertEqual(
            {f["name"]: f["is_async"] for f in parsed["functions"]},
            {"kept": False, "load": True, "View": False},
        )
        self.assertEqual([v["name"] for v in parsed["variables"]], ["url", "glob"])

    def test_javascript_parser_is_linear_on_hostile_input(self):
        for fragment in ("/* ", "import {", "export ", "`${", '"\\', "function" + " " * 5000):
            with self.subTest(fragment=fragment[:12]):
                source = fragment * (1_000_000 // len(fragment))
                started = time.perf_counter()
                self.parse(js_parser, "a.js", source)
                self.assertLess(time.perf_counter() - started, 5)


class UploadTests(unittest.TestCase):
    def setUp(self):
        main._request_buckets.clear()
        self.client = TestClient(main.app, raise_server_exceptions=False)

    def upload(self, entries):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, content in entries:
                archive.writestr(name, content)
        return self.client.post(
            "/api/upload", files={"file": ("repo.zip", buffer.getvalue())}
        )

    def files_in(self, response) -> set[str]:
        self.assertEqual(response.status_code, 200, response.text)
        session = response.json()["session_id"]
        result = self.client.get(f"/api/analysis/{session}").json()
        return {
            node["id"]
            for node in result["dependency_graph"]["nodes"]
            if node["type"] == "file"
        }

    def test_zip_with_assets_symlinks_and_mac_metadata(self):
        link = zipfile.ZipInfo("repo/link.py")
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        response = self.upload([
            ("repo/main.py", "x = 1"),
            ("repo/README.md", "# hi"),
            ("repo/photo.png", b"0" * (3 << 20)),
            ("repo/node_modules/x/index.js", "1"),
            ("__MACOSX/repo/._main.py", b"\x00"),
            (link, "/etc/passwd"),
        ])
        self.assertEqual(self.files_in(response), {"main.py"})

    def test_root_files_keep_the_source_folder_name(self):
        response = self.upload([("README.md", "# hi"), ("src/main.py", "x = 1")])
        self.assertEqual(self.files_in(response), {"src/main.py"})

    def test_oversized_source_file_is_skipped_and_reported(self):
        response = self.upload([("a.py", "x = 1"), ("big.py", b"#" * (3 << 20))])
        self.assertEqual(self.files_in(response), {"a.py"})
        session = response.json()["session_id"]
        summary = self.client.get(f"/api/analysis/{session}").json()["summary"]
        self.assertTrue(summary["truncated"])

    def test_conflicting_paths_are_a_client_error(self):
        response = self.upload([("a.py", "x"), ("a.py/b.py", "x")])
        self.assertEqual(response.status_code, 400)

    def test_entry_count_is_checked_before_parsing(self):
        with (
            mock.patch.object(repo_loader, "MAX_ARCHIVE_ENTRIES", 2),
            mock.patch.object(repo_loader.zipfile, "ZipFile") as zip_file,
        ):
            buffer = b"PK\x01\x02" * 3
            response = self.client.post("/api/upload", files={"file": ("r.zip", buffer)})
        self.assertEqual(response.status_code, 400)
        zip_file.assert_not_called()

    def test_chunked_body_over_the_limit_returns_413(self):
        def body():
            yield b'--x\r\nContent-Disposition: form-data; name="file"; filename="a.zip"\r\n\r\n'
            for _ in range(56):
                yield b"0" * (1 << 20)
            yield b"\r\n--x--\r\n"

        response = self.client.post(
            "/api/upload",
            content=body(),
            headers={"Content-Type": "multipart/form-data; boundary=x"},
        )
        self.assertEqual(response.status_code, 413)

    def test_internal_errors_do_not_leak_details(self):
        with mock.patch("app.routers.upload.analyze", side_effect=ValueError("secret")):
            response = self.upload([("a.py", "x = 1")])
        self.assertEqual(response.status_code, 500)
        self.assertNotIn("secret", response.text)

    def test_rate_limit_response_keeps_cors_headers(self):
        origin = {"Origin": "http://localhost:5173"}
        with mock.patch.object(main, "MAX_UPLOADS_PER_MINUTE", 0):
            response = self.client.post("/api/upload", headers=origin)
        self.assertEqual(response.status_code, 429)
        self.assertEqual(
            response.headers["access-control-allow-origin"], origin["Origin"]
        )


@unittest.skipUnless(os.name == "posix", "uses a shell script as a fake git")
class CloneLimitTests(unittest.TestCase):
    def clone_with_fake_git(self, script: str, **limits):
        with tempfile.TemporaryDirectory() as tmp:
            fake_git = Path(tmp) / "git"
            fake_git.write_text(f"#!/bin/sh\n{script}\n")
            fake_git.chmod(0o755)
            workspaces = Path(tmp) / "workspaces"
            workspaces.mkdir()
            path = f"{tmp}{os.pathsep}{os.environ['PATH']}"
            with (
                mock.patch.dict(os.environ, {"PATH": path}),
                mock.patch.object(tempfile, "tempdir", str(workspaces)),
                mock.patch.multiple(repo_loader, CLONE_POLL_SECONDS=0.05, **limits),
            ):
                try:
                    repo_loader.load_from_github("https://github.com/owner/repo")
                finally:
                    self.assertEqual(list(workspaces.iterdir()), [])

    def test_clone_time_is_limited(self):
        with self.assertRaises(TimeoutError):
            self.clone_with_fake_git("sleep 30", MAX_GITHUB_CLONE_SECONDS=0.1)

    def test_clone_size_is_limited(self):
        script = (
            'for target; do :; done\nmkdir -p "$target"\n'
            'head -c 100000 /dev/zero > "$target/pack"\nsleep 30'
        )
        with self.assertRaisesRegex(repo_loader.RepositoryError, "clone limit"):
            self.clone_with_fake_git(script, MAX_CLONE_BYTES=1000)

    def test_failed_clone_is_reported(self):
        with self.assertRaisesRegex(repo_loader.RepositoryError, "could not be cloned"):
            self.clone_with_fake_git("exit 128")


if __name__ == "__main__":
    unittest.main()
