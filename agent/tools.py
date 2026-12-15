"""Workspace-confined tools and conservative command allowlist."""
from pathlib import Path
import os
import re
import shlex
import subprocess
import zipfile

PROTECTED_PARTS = {".git", ".github", "__pycache__", ".venv", "node_modules"}
MAX_READ = 20000
MAX_WRITE = 500_000
MAX_OUTPUT = 12000

class ToolError(Exception):
    pass

class ToolBox:
    def __init__(self, project_root: Path, tool_timeout: int = 180):
        self.root = project_root.resolve()
        self.tool_timeout = tool_timeout
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, value):
        if not isinstance(value, str) or not value.strip():
            raise ToolError("Path must be a non-empty string")
        p = Path(value)
        if p.is_absolute():
            raise ToolError("Absolute paths are not allowed")
        resolved = (self.root / p).resolve()
        if resolved != self.root and self.root not in resolved.parents:
            raise ToolError("Path escapes project root")
        if any(part in PROTECTED_PARTS for part in resolved.relative_to(self.root).parts):
            raise ToolError("Access to protected directories is blocked")
        return resolved

    def list_files(self, path="."):
        base = self._path(path)
        if not base.exists():
            raise ToolError(f"Not found: {path}")
        if not base.is_dir():
            return {"files": [str(base.relative_to(self.root))]}
        items = []
        for p in sorted(base.rglob("*")):
            if any(part in PROTECTED_PARTS for part in p.relative_to(self.root).parts):
                continue
            if p.is_file():
                items.append(str(p.relative_to(self.root)))
            if len(items) >= 500:
                break
        return {"files": items, "truncated": len(items) >= 500}

    def read_file(self, path, max_chars=MAX_READ):
        p = self._path(path)
        if not p.is_file():
            raise ToolError(f"File not found: {path}")
        limit = min(max(int(max_chars), 1), MAX_READ)
        try:
            content = p.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            raise ToolError("File is not UTF-8 text")
        return {"path": path, "content": content[:limit],
                "truncated": len(content) > limit}

    def write_file(self, path, content):
        if not isinstance(content, str) or len(content.encode("utf-8")) > MAX_WRITE:
            raise ToolError("Content must be text no larger than 500 KB")
        p = self._path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return {"written": path, "bytes": len(content.encode("utf-8"))}

    def delete_file(self, path):
        p = self._path(path)
        if not p.is_file():
            raise ToolError("Only existing files can be deleted")
        p.unlink()
        return {"deleted": path}

    def search_text(self, query, path="."):
        if not isinstance(query, str) or not query:
            raise ToolError("query must be non-empty")
        base = self._path(path)
        matches = []
        files = [base] if base.is_file() else list(base.rglob("*"))
        for p in files:
            if not p.is_file() or any(x in PROTECTED_PARTS for x in p.relative_to(self.root).parts):
                continue
            try:
                lines = p.read_text(encoding="utf-8").splitlines()
            except (UnicodeDecodeError, OSError):
                continue
            for number, line in enumerate(lines, 1):
                if query.lower() in line.lower():
                    matches.append({"file": str(p.relative_to(self.root)),
                                    "line": number, "text": line[:300]})
                    if len(matches) >= 100:
                        return {"matches": matches, "truncated": True}
        return {"matches": matches, "truncated": False}

    def unzip(self, archive, destination):
        src = self._path(archive)
        dest = self._path(destination)
        if not src.is_file() or not zipfile.is_zipfile(src):
            raise ToolError("Archive does not exist or is not a valid ZIP")
        dest.mkdir(parents=True, exist_ok=True)
        count = 0
        total = 0
        with zipfile.ZipFile(src) as zf:
            for info in zf.infolist():
                name = info.filename
                target = (dest / name).resolve()
                if target != self.root and self.root not in target.parents:
                    raise ToolError("ZIP contains a path-traversal entry")
                # Reject symlink entries.
                mode = (info.external_attr >> 16) & 0o170000
                if mode == 0o120000:
                    raise ToolError("ZIP symlink entries are not allowed")
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                total += info.file_size
                if total > 300 * 1024 * 1024:
                    raise ToolError("ZIP expands beyond 300 MB limit")
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info) as inp, target.open("wb") as out:
                    out.write(inp.read(300 * 1024 * 1024 + 1))
                count += 1
        return {"extracted_files": count, "destination": destination}

    def zip(self, source, destination):
        src = self._path(source)
        dst = self._path(destination)
        if not src.exists():
            raise ToolError("Source does not exist")
        dst.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as zf:
            paths = [src] if src.is_file() else sorted(src.rglob("*"))
            for p in paths:
                if p.is_file() and p.resolve() != dst.resolve():
                    if any(x in PROTECTED_PARTS for x in p.relative_to(self.root).parts):
                        continue
                    zf.write(p, p.relative_to(src.parent))
        return {"created": destination, "bytes": dst.stat().st_size}

    def run_command(self, argv, timeout=None):
        if not isinstance(argv, list) or not argv or not all(isinstance(x, str) for x in argv):
            raise ToolError("argv must be a non-empty array of strings")
        if len(argv) > 20 or any(len(x) > 300 for x in argv):
            raise ToolError("Command arguments exceed limits")
        # No shell, interpreters, network clients, privilege tools, or package managers.
        allowed = {
            ("python", "-m", "compileall"),
            ("python", "-m", "pytest"),
            ("python", "-m", "unittest"),
            ("pytest",),
            ("npm", "test"),
            ("npm", "run", "build"),
            ("npm", "run", "test"),
        }
        prefix = tuple(argv[:3]) if argv[0] == "python" and len(argv) >= 3 else tuple(argv[:2]) if argv[0] == "npm" and len(argv) >= 2 else (argv[0],)
        if prefix not in allowed:
            raise ToolError("Command is not allowlisted. Allowed: Python compileall/pytest/unittest and npm test/run build/run test.")
        if any(x in {";", "&&", "||", "|", ">", "<", "`"} for x in argv):
            raise ToolError("Shell operators are not allowed")
        env = {"PATH": os.environ.get("PATH", ""), "CI": "true",
               "HOME": str(self.root / ".agent-home"), "PYTHONIOENCODING": "utf-8"}
        (self.root / ".agent-home").mkdir(exist_ok=True)
        try:
            proc = subprocess.run(
                argv, cwd=self.root, env=env, text=True,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                timeout=min(int(timeout or self.tool_timeout), self.tool_timeout),
                check=False,
            )
            return {"returncode": proc.returncode, "output": proc.stdout[-MAX_OUTPUT:]}
        except subprocess.TimeoutExpired as exc:
            output = exc.stdout or ""
            if isinstance(output, bytes):
                output = output.decode("utf-8", "replace")
            return {"returncode": 124, "output": str(output)[-MAX_OUTPUT:] + "\n[TIMEOUT]"}
        except FileNotFoundError as exc:
            return {"returncode": 127, "output": str(exc)}

    def call(self, name, args):
        if not isinstance(args, dict):
            raise ToolError("Tool args must be an object")
        methods = {
            "list_files": self.list_files,
            "read_file": self.read_file,
            "write_file": self.write_file,
            "delete_file": self.delete_file,
            "search_text": self.search_text,
            "unzip": self.unzip,
            "zip": self.zip,
            "run_command": self.run_command,
        }
        if name not in methods:
            raise ToolError(f"Unknown tool: {name}")
        return methods[name](**args)
