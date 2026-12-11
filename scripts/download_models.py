#!/usr/bin/env python3
"""Zero-dependency parallel offline model downloader for General-KB via ModelScope HTTP API.

Uses only Python's standard library (urllib + json + concurrent.futures) — no pip installs!
Downloads Embedding + Reranker concurrently and renders a single compact horizontal progress bar.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
from pathlib import Path
import sys
import threading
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
CHUNK_BYTES = 512 * 1024  # 512 KiB
BAR_WIDTH = 28
MAX_WORKERS = 4


def _append_log(log_file: Path | None, message: str) -> None:
    if log_file is None:
        return
    try:
        with log_file.open("a", encoding="utf-8") as f:
            f.write(message + "\n")
    except OSError:
        pass


def _list_repo_files(repo_id: str) -> list[dict]:
    url = f"https://modelscope.cn/api/v1/models/{repo_id}/repo/files?Recursive=True"
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return [f for f in data.get("Data", {}).get("Files", []) if f.get("Type") == "blob"]


def _render_bar(done_bytes: int, total_bytes: int, speed_bps: float, done: bool = False) -> None:
    pct = 100 if total_bytes <= 0 else min(100, int(done_bytes * 100 / total_bytes))
    filled = int(BAR_WIDTH * pct / 100)
    bar = "█" * filled + "░" * (BAR_WIDTH - filled)
    dl_mb = done_bytes / 1048576
    tot_mb = total_bytes / 1048576
    speed_mb = speed_bps / 1048576
    tag = "[ OK ]" if done else "[DOWN]"
    line = f"\r{tag} 模型并行下载 [{bar}] {pct:3d}%  {dl_mb:6.1f}/{tot_mb:.1f} MB  {speed_mb:5.1f} MB/s   "
    sys.stdout.write(line)
    if done:
        sys.stdout.write("\n")
    sys.stdout.flush()


def main() -> None:
    parser = argparse.ArgumentParser(description="从阿里魔搭 (ModelScope) 零依赖并行下载 General-KB 本地模型")
    parser.add_argument("--skip-llm", action="store_true", help="跳过 5GB 本地 LLM GGUF 下载")
    parser.add_argument("--log-file", type=Path, default=None, help="可选日志文件路径（仅写入干净汇总行）")
    args = parser.parse_args()

    MODELS_DIR.mkdir(parents=True, exist_ok=True)

    targets: list[tuple[str, Path, str | None]] = [
        (EMBEDDING_REPO, MODELS_DIR / "embedding" / EMBEDDING_REPO, None),
        (RERANKER_REPO, MODELS_DIR / "reranking" / RERANKER_REPO, None),
    ]
    if not args.skip_llm:
        targets.append((LLM_REPO, MODELS_DIR / "llm" / "Qwen", LLM_FILENAME))

    # 1. 并行拉取所有目标仓库的文件清单
    tasks: list[tuple[str, str, Path, int]] = []
    total_bytes = 0
    done_bytes = 0

    for repo_id, target_dir, only_file in targets:
        files = _list_repo_files(repo_id)
        if only_file:
            files = [f for f in files if f["Path"] == only_file]
        if not files:
            raise RuntimeError(f"未在 ModelScope 仓库 {repo_id} 中找到目标文件")
        for f in files:
            rel = f["Path"]
            size = int(f.get("Size") or 0)
            dest = target_dir / rel
            total_bytes += size
            if dest.exists() and size > 0 and dest.stat().st_size == size:
                done_bytes += size
            else:
                tasks.append((repo_id, rel, dest, size))

    if not tasks:
        _render_bar(total_bytes, total_bytes, 0.0, done=True)
        _append_log(args.log_file, f"[ OK ] 全部本地模型已就绪 ({total_bytes / 1048576:.1f} MB)")
        return

    # 2. 多线程并行下载，单行汇总进度条原地刷新
    lock = threading.Lock()
    state = {"done": done_bytes, "session": 0, "last_draw": 0.0}
    start_ts = time.monotonic()
    _render_bar(done_bytes, total_bytes, 0.0, done=False)

    def _worker(repo_id: str, rel: str, dest: Path, expected_size: int) -> None:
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
                now = time.monotonic()
                with lock:
                    state["done"] += n
                    state["session"] += n
                    if now - state["last_draw"] >= 0.15:
                        elapsed = max(0.001, now - start_ts)
                        _render_bar(state["done"], total_bytes, state["session"] / elapsed, done=False)
                        state["last_draw"] = now
        part_path.replace(dest)

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        futures = [pool.submit(_worker, *t) for t in tasks]
        for fut in as_completed(futures):
            fut.result()  # 若任一下载失败立即抛出异常

    elapsed = max(0.001, time.monotonic() - start_ts)
    _render_bar(max(state["done"], total_bytes), total_bytes, state["session"] / elapsed, done=True)
    _append_log(
        args.log_file,
        f"[ OK ] 全部模型并行下载完成 ({total_bytes / 1048576:.1f} MB, 均值 {state['session'] / elapsed / 1048576:.1f} MB/s)",
    )


if __name__ == "__main__":
    main()
