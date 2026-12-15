"""Entry point: unpack inputs, run bounded tool loop, produce two artifacts."""
import json
import os
import re
import shutil
import sys
import time
import zipfile
from pathlib import Path

from model import SYSTEM_PROMPT, ask
from tools import ToolBox, ToolError

REPO = Path(__file__).resolve().parents[1]
WORK = Path(os.getenv("AGENT_WORKDIR", REPO / "agent-work")).resolve()
INPUT = REPO / "workspace"
PROJECT = WORK / "project"
OUTPUT = WORK / "output"
MAX_STEPS = int(os.getenv("AGENT_MAX_STEPS", "30"))
TOOL_TIMEOUT = int(os.getenv("AGENT_TOOL_TIMEOUT", "180"))

def safe_extract_initial(src: Path, dest: Path):
    dest.mkdir(parents=True, exist_ok=True)
    total = 0
    with zipfile.ZipFile(src) as zf:
        for info in zf.infolist():
            target = (dest / info.filename).resolve()
            if target != dest.resolve() and dest.resolve() not in target.parents:
                raise ValueError(f"Unsafe ZIP entry in {src.name}: {info.filename}")
            mode = (info.external_attr >> 16) & 0o170000
            if mode == 0o120000:
                raise ValueError(f"Symlink ZIP entry rejected: {info.filename}")
            total += info.file_size
            if total > 300 * 1024 * 1024:
                raise ValueError(f"{src.name} expands beyond 300 MB")
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info) as inp, target.open("wb") as out:
                    shutil.copyfileobj(inp, out, length=1024 * 1024)

def inventory(root: Path, limit=250):
    result = []
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(root)
        if any(x in {".git", ".venv", "node_modules", "__pycache__"} for x in rel.parts):
            continue
        result.append(str(rel))
        if len(result) >= limit:
            break
    return result

def parse_json(raw):
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", raw, re.S)
        if match:
            return json.loads(match.group(0))
        raise ValueError("Model did not return valid JSON")

def main():
    OUTPUT.mkdir(parents=True, exist_ok=True)
    PROJECT.mkdir(parents=True, exist_ok=True)
    log = []
    start = time.time()
    prompt_path = REPO / "prompt.txt"
    if not prompt_path.exists():
        raise FileNotFoundError("Repository root prompt.txt is missing")
    user_prompt = prompt_path.read_text(encoding="utf-8").strip()
    if not user_prompt:
        raise ValueError("prompt.txt is empty")

    archives = sorted(INPUT.glob("*.zip")) if INPUT.exists() else []
    if not archives:
        raise FileNotFoundError("No .zip files found in workspace/")
    for archive in archives:
        destination = PROJECT / archive.stem
        safe_extract_initial(archive, destination)
        log.append(f"INPUT: extracted {archive.name} -> {destination.relative_to(PROJECT)}")

    toolbox = ToolBox(PROJECT, TOOL_TIMEOUT)
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content":
            "USER TASK (from prompt.txt):\n" + user_prompt +
            "\n\nPROJECT FILE INVENTORY:\n" + json.dumps(inventory(PROJECT), ensure_ascii=False) +
            "\n\nStart by inspecting relevant files. Use tools one at a time. Finish with a final summary."}
    ]
    final_summary = "Agent berhenti tanpa ringkasan final."
    status = "completed"
    for step in range(1, MAX_STEPS + 1):
        try:
            raw = ask(messages)
            response = parse_json(raw)
        except Exception as exc:
            log.append(f"STEP {step}: model/JSON error: {exc}")
            status = "failed"
            final_summary = f"Agent gagal membaca respons model: {exc}"
            break

        if response.get("action") == "final":
            final_summary = str(response.get("summary", "Tugas selesai tanpa ringkasan."))[:5000]
            log.append(f"STEP {step}: final response received")
            break
        if response.get("action") != "tool":
            result = {"error": "Expected action=tool or action=final"}
            tool_name = "invalid"
        else:
            tool_name = str(response.get("tool", ""))
            try:
                result = toolbox.call(tool_name, response.get("args", {}))
            except (ToolError, TypeError, ValueError, OSError) as exc:
                result = {"error": str(exc)}
        log.append(f"STEP {step}: {tool_name} -> {json.dumps(result, ensure_ascii=False)[:1500]}")
        messages.append({"role": "assistant", "content": raw})
        messages.append({"role": "user", "content":
            "TOOL RESULT for " + tool_name + ":\n" +
            json.dumps(result, ensure_ascii=False)[:12000] +
            "\nContinue the task. Return exactly one JSON action."})
    else:
        status = "limit_reached"
        final_summary = f"Batas langkah agent ({MAX_STEPS}) tercapai. Periksa hasil parsial dan laporan."

    # Always package current project contents, including partial work on failure.
    archive_out = OUTPUT / "hasil-build-atau-coding.zip"
    with zipfile.ZipFile(archive_out, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(PROJECT.rglob("*")):
            if p.is_file() and not any(x in {".git", ".venv", "node_modules", "__pycache__", ".agent-home"} for x in p.relative_to(PROJECT).parts):
                zf.write(p, p.relative_to(PROJECT))

    elapsed = round(time.time() - start, 1)
    report = [
        "LAPORAN AUTONOMOUS CODING AGENT",
        "=" * 40,
        f"Status: {status}",
        f"Model: {os.getenv('OLLAMA_MODEL', 'deepseek-coder:6.7b')}",
        f"Durasi: {elapsed} detik",
        f"Jumlah ZIP input: {len(archives)}",
        "",
        "INSTRUKSI:",
        user_prompt,
        "",
        "RINGKASAN AI:",
        final_summary,
        "",
        "RIWAYAT LANGKAH:",
        *log,
        "",
        "CATATAN:",
        "- Hasil ZIP berisi isi folder project hasil ekstraksi dan perubahan agent.",
        "- Periksa hasil secara manual sebelum dipakai atau dipublikasikan.",
    ]
    (OUTPUT / "penjelasan-ai.txt").write_text("\n".join(report), encoding="utf-8")
    print("\n".join(report))
    if status == "failed":
        sys.exit(1)

if __name__ == "__main__":
    main()
