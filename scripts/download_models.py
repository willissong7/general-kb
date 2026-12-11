#!/usr/bin/env python3
"""Zero-dependency offline model downloader for General-KB via ModelScope HTTP API.

Uses only Python's standard library (urllib + json) — no `pip install modelscope` required!
Downloads required local models into ./data/models/ grouped by capability -> vendor:
  1. Qwen/Qwen3-Embedding-0.6B  -> data/models/embedding/Qwen/Qwen3-Embedding-0.6B
  2. BAAI/bge-reranker-v2-m3    -> data/models/reranking/BAAI/bge-reranker-v2-m3
  3. Qwen3-8B-Q4_K_M.gguf       -> data/models/llm/Qwen/Qwen3-8B-Q4_K_M.gguf (skipped when --skip-llm)

Idempotent: skips any file already present on disk with matching byte size.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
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
CHUNK_BYTES = 1024 * 1024  # 1 MiB


def _list_repo_files(repo_id: str) -> list[dict]:
    url = f"https://modelscope.cn/api/v1/models/{repo_id}/repo/files?Recursive=True"
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return [f for f in data.get("Data", {}).get("Files", []) if f.get("Type") == "blob"]


def _download_file(repo_id: str, remote_path: str, dest: Path, expected_size: int) -> None:
    if dest.exists() and expected_size > 0 and dest.stat().st_size == expected_size:
        return

    dest.parent.mkdir(parents=True, exist_ok=True)
    part_path = dest.with_suffix(dest.suffix + ".part")
    url = (
        f"https://modelscope.cn/api/v1/models/{repo_id}/repo"
        f"?Revision=master&FilePath={urllib.parse.quote(remote_path)}"
    )
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=60) as resp, part_path.open("wb") as out:
        total = expected_size or int(resp.headers.get("Content-Length") or 0)
        downloaded = 0
        last_pct = -10
        while True:
            chunk = resp.read(CHUNK_BYTES)
            if not chunk:
                break
            out.write(chunk)
            downloaded += len(chunk)
            if total >= 10 * 1024 * 1024:  # 大于 10 MB 的权重文件打印进度
                pct = int(downloaded * 100 / total)
                if pct >= last_pct + 10 or downloaded == total:
                    last_pct = pct
                    print(
                        f"    下载 {remote_path}: {downloaded / 1048576:.1f} / {total / 1048576:.1f} MB ({pct}%)",
                        flush=True,
                    )
    part_path.replace(dest)


def download_repo(repo_id: str, target_dir: Path, label: str, only_file: str | None = None) -> None:
    print(f"[INFO] 正在从阿里魔搭 (ModelScope) 检查/下载 {label}: {repo_id}", flush=True)
    files = _list_repo_files(repo_id)
    if only_file:
        files = [f for f in files if f["Path"] == only_file]
    if not files:
        raise RuntimeError(f"未在 ModelScope 仓库 {repo_id} 中找到目标文件")

    total_files = len(files)
    for idx, f in enumerate(files, start=1):
        rel = f["Path"]
        size = int(f.get("Size") or 0)
        dest = target_dir / rel
        if dest.exists() and size > 0 and dest.stat().st_size == size:
            continue
        if size < 10 * 1024 * 1024:
            print(f"  [{idx}/{total_files}] {rel}", flush=True)
        _download_file(repo_id, rel, dest, size)
    print(f"[ OK ] {label} 已就绪 -> {target_dir}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="从阿里魔搭 (ModelScope) 零依赖下载 General-KB 本地模型")
    parser.add_argument("--skip-llm", action="store_true", help="跳过 5GB 本地 LLM GGUF 下载")
    args = parser.parse_args()

    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    print("=" * 60)
    print("  General-KB 离线模型下载器 (ModelScope 直连 · 零依赖)")
    print(f"  目标目录: {MODELS_DIR}")
    print("=" * 60)

    download_repo(EMBEDDING_REPO, MODELS_DIR / "embedding" / EMBEDDING_REPO, "Embedding 模型")
    download_repo(RERANKER_REPO, MODELS_DIR / "reranking" / RERANKER_REPO, "Reranker 模型")
    if not args.skip_llm:
        download_repo(LLM_REPO, MODELS_DIR / "llm" / "Qwen", "LLM GGUF 模型", only_file=LLM_FILENAME)
    else:
        print("[SKIP] 已启用 --skip-llm，跳过 5GB 本地 LLM GGUF 下载。")

    print("[DONE] 模型准备完毕。")


if __name__ == "__main__":
    main()
