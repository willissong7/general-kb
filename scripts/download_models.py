#!/usr/bin/env python3
"""Zero-dependency offline model downloader for General-KB via ModelScope HTTP API.

Uses only Python's standard library (urllib + json) — no `pip install modelscope` required!
Renders a compact single-line horizontal progress bar per model (repo-level total progress).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import time
import urllib.parse
import urllib.request

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
MODELS_DIR = PROJECT_ROOT / "data" / "models"

EMBEDDING_REPO = "Qwen/Qwen3-Embedding-0.6B"
RERANKER_REPO = "BAAI/bge-reranker-v2-m3"
LLM_REPO = "Qwen/Qwen3-8B-GGUF"
LLM_FILENAME = "Qwen3-8B-Q4_K_M.gguf"

HEADERS = {"User-Agent": "Mozilla/5.0 (General-KB Model Downloader)"}
CHUNK_BYTES = 512 * 1024  # 512 KiB for smooth progress updates
BAR_WIDTH = 28


def _append_log(log_file: Path | None, message: str) -> None:
    if log_file is None:
        return
    try:
        with log_file.open("a", encoding="utf-8") as f:
            f.write(message + "\n")
    except OSError:
        pass


def _render_bar(label: str, done_bytes: int, total_bytes: int, speed_bps: float, done: bool = False) -> None:
    pct = 100 if total_bytes <= 0 else min(100, int(done_bytes * 100 / total_bytes))
    filled = int(BAR_WIDTH * pct / 100)
    bar = "█" * filled + "░" * (BAR_WIDTH - filled)
    dl_mb = done_bytes / 1048576
    tot_mb = total_bytes / 1048576
    speed_mb = speed_bps / 1048576
    tag = "[ OK ]" if done else "[DOWN]"
    line = f"\r{tag} {label:<12} [{bar}] {pct:3d}%  {dl_mb:6.1f}/{tot_mb:.1f} MB  {speed_mb:5.1f} MB/s   "
    sys.stdout.write(line)
    if done:
        sys.stdout.write("\n")
    sys.stdout.flush()


def _list_repo_files(repo_id: str) -> list[dict]:
    url = f"https://modelscope.cn/api/v1/models/{repo_id}/repo/files?Recursive=True"
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return [f for f in data.get("Data", {}).get("Files", []) if f.get("Type") == "blob"]


def download_repo(
    repo_id: str,
    target_dir: Path,
    label: str,
    only_file: str | None = None,
    log_file: Path | None = None,
) -> None:
    files = _list_repo_files(repo_id)
    if only_file:
        files = [f for f in files if f["Path"] == only_file]
    if not files:
        raise RuntimeError(f"未在 ModelScope 仓库 {repo_id} 中找到目标文件")

    total_bytes = sum(int(f.get("Size") or 0) for f in files)
    done_bytes = 0
    for f in files:
        dest = target_dir / f["Path"]
        size = int(f.get("Size") or 0)
        if dest.exists() and size > 0 and dest.stat().st_size == size:
            done_bytes += size

    if done_bytes >= total_bytes and total_bytes > 0:
        _render_bar(label, total_bytes, total_bytes, 0.0, done=True)
        _append_log(log_file, f"[ OK ] {label} ({repo_id}) 本地已就绪 -> {target_dir}")
        return

    start_ts = time.monotonic()
    downloaded_session = 0
    last_draw = 0.0
    _render_bar(label, done_bytes, total_bytes, 0.0, done=False)

    for f in files:
        rel = f["Path"]
        size = int(f.get("Size") or 0)
        dest = target_dir / rel
        if dest.exists() and size > 0 and dest.stat().st_size == size:
            continue

        dest.parent.mkdir(parents=True, exist_ok=True)
        part_path = dest.with_suffix(dest.suffix + ".part")
        url = (
            f"https://modelscope.cn/api/v1/models/{repo_id}/repo"
            f"?Revision=master&FilePath={urllib.parse.quote(rel)}"
        )
        req = urllib.request.Request(url, headers=HEADERS)
        with urllib.request.urlopen(req, timeout=60) as resp, part_path.open("wb") as out:
            while True:
                chunk = resp.read(CHUNK_BYTES)
                if not chunk:
                    break
                out.write(chunk)
                n = len(chunk)
                done_bytes += n
                downloaded_session += n
                now = time.monotonic()
                if now - last_draw >= 0.15:
                    elapsed = max(0.001, now - start_ts)
                    _render_bar(label, done_bytes, total_bytes, downloaded_session / elapsed, done=False)
                    last_draw = now
        part_path.replace(dest)

    elapsed = max(0.001, time.monotonic() - start_ts)
    _render_bar(label, max(done_bytes, total_bytes), total_bytes, downloaded_session / elapsed, done=True)
    _append_log(
        log_file,
        f"[ OK ] {label} ({repo_id}) 下载完成 ({total_bytes / 1048576:.1f} MB) -> {target_dir}",
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="从阿里魔搭 (ModelScope) 零依赖下载 General-KB 本地模型")
    parser.add_argument("--skip-llm", action="store_true", help="跳过 5GB 本地 LLM GGUF 下载")
    parser.add_argument("--log-file", type=Path, default=None, help="可选日志文件路径（仅写入干净汇总行）")
    args = parser.parse_args()

    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    download_repo(EMBEDDING_REPO, MODELS_DIR / "embedding" / EMBEDDING_REPO, "Embedding", log_file=args.log_file)
    download_repo(RERANKER_REPO, MODELS_DIR / "reranking" / RERANKER_REPO, "Reranker", log_file=args.log_file)
    if not args.skip_llm:
        download_repo(LLM_REPO, MODELS_DIR / "llm" / "Qwen", "LLM-GGUF", only_file=LLM_FILENAME, log_file=args.log_file)


if __name__ == "__main__":
    main()
