#!/usr/bin/env python3
"""Zero-dependency parallel offline model downloader for General-KB via ModelScope HTTP API.

Uses only Python's standard library (urllib + json + concurrent.futures) — no pip installs!
Downloads Embedding + Reranker concurrently and renders one live horizontal progress bar per model.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import os
from pathlib import Path
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def _enable_windows_vt() -> None:
    """Enable ANSI/VT100 escape sequences on Windows consoles for multi-line in-place progress."""
    if os.name != "nt":
        return
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
        mode = ctypes.c_uint32()
        if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            kernel32.SetConsoleMode(handle, mode.value | 0x0004)  # ENABLE_VIRTUAL_TERMINAL_PROCESSING
    except Exception:
        pass


PROJECT_ROOT = Path(__file__).resolve().parent.parent
MODELS_DIR = PROJECT_ROOT / "data" / "models"

EMBEDDING_REPO = "Qwen/Qwen3-Embedding-0.6B"
RERANKER_REPO = "BAAI/bge-reranker-v2-m3"
LLM_REPO = "Qwen/Qwen3-8B-GGUF"
LLM_FILENAME = "Qwen3-8B-Q4_K_M.gguf"

HEADERS = {"User-Agent": "Mozilla/5.0 (General-KB Model Downloader)"}
CHUNK_BYTES = 512 * 1024  # 512 KiB
BAR_WIDTH = 22
MAX_WORKERS = 4
MAX_RETRIES = 10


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
    last_err: Exception | None = None
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=20) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            return [f for f in data.get("Data", {}).get("Files", []) if f.get("Type") == "blob"]
        except Exception as exc:
            last_err = exc
            if attempt < MAX_RETRIES:
                time.sleep(min(10, 2 * attempt))
    raise RuntimeError(f"获取 ModelScope 仓库 {repo_id} 文件清单失败（已重试 {MAX_RETRIES} 次）: {last_err}")


def _format_bar_line(label: str, done_bytes: int, total_bytes: int, speed_bps: float, is_done: bool) -> str:
    pct = 100 if total_bytes <= 0 else min(100, int(done_bytes * 100 / total_bytes))
    filled = int(BAR_WIDTH * pct / 100)
    bar = "█" * filled + "░" * (BAR_WIDTH - filled)
    dl_mb = done_bytes / 1048576
    tot_mb = total_bytes / 1048576
    speed_mb = speed_bps / 1048576
    tag = "[ OK ]" if is_done else "[DOWN]"
    return f"{tag} {label:<22} [{bar}] {pct:3d}%  {dl_mb:6.1f}/{tot_mb:6.1f} MB  {speed_mb:5.1f} MB/s"


def main() -> None:
    _enable_windows_vt()

    parser = argparse.ArgumentParser(description="从阿里魔搭 (ModelScope) 零依赖并行下载 General-KB 本地模型")
    parser.add_argument("--skip-llm", action="store_true", help="跳过 5GB 本地 LLM GGUF 下载")
    parser.add_argument("--log-file", type=Path, default=None, help="可选日志文件路径（仅写入干净汇总行）")
    args = parser.parse_args()

    MODELS_DIR.mkdir(parents=True, exist_ok=True)

    # (label, repo_id, target_dir, only_file)
    targets: list[tuple[str, str, Path, str | None]] = [
        ("Embedding (Qwen3-0.6B)", EMBEDDING_REPO, MODELS_DIR / "embedding" / EMBEDDING_REPO, None),
        ("Reranker  (bge-m3)", RERANKER_REPO, MODELS_DIR / "reranking" / RERANKER_REPO, None),
    ]
    if not args.skip_llm:
        targets.append(("LLM-GGUF  (Qwen3-8B)", LLM_REPO, MODELS_DIR / "llm" / "Qwen", LLM_FILENAME))

    # 1. 拉取各模型文件清单并初始化每行状态
    model_states: list[dict] = []
    tasks: list[tuple[int, str, str, Path, int, int]] = []

    for idx, (label, repo_id, target_dir, only_file) in enumerate(targets):
        files = _list_repo_files(repo_id)
        if only_file:
            files = [f for f in files if f["Path"] == only_file]
        if not files:
            raise RuntimeError(f"未在 ModelScope 仓库 {repo_id} 中找到目标文件")

        total_b = 0
        done_b = 0
        pending_count = 0
        for f in files:
            rel = f["Path"]
            size = int(f.get("Size") or 0)
            dest = target_dir / rel
            part_path = dest.with_suffix(dest.suffix + ".part")
            total_b += size
            if dest.exists() and size > 0 and dest.stat().st_size == size:
                done_b += size
            else:
                init_part = 0
                if part_path.exists():
                    psize = part_path.stat().st_size
                    if 0 < psize < size:
                        init_part = psize
                        done_b += init_part
                    elif size > 0 and psize > size:
                        try:
                            part_path.unlink()
                        except OSError:
                            pass
                pending_count += 1
                tasks.append((idx, repo_id, rel, dest, size, init_part))

        model_states.append(
            {
                "label": label,
                "repo_id": repo_id,
                "target_dir": target_dir,
                "total": total_b,
                "done": done_b,
                "session": 0,
                "pending": pending_count,
                "start_ts": time.monotonic(),
                "end_ts": None,
            }
        )

    n_rows = len(model_states)
    lock = threading.Lock()
    draw_state = {"printed": False, "last_draw": 0.0}

    def _draw_all(force: bool = False) -> None:
        now = time.monotonic()
        if not force and (now - draw_state["last_draw"]) < 0.15:
            return
        draw_state["last_draw"] = now
        buf: list[str] = []
        if draw_state["printed"]:
            buf.append(f"\033[{n_rows}A")
        for st in model_states:
            is_done = st["pending"] == 0
            end_t = st["end_ts"] if st["end_ts"] is not None else now
            elapsed = max(0.001, end_t - st["start_ts"])
            speed = (st["session"] / elapsed) if st["session"] > 0 else 0.0
            line = _format_bar_line(st["label"], min(st["done"], st["total"]), st["total"], speed, is_done)
            buf.append(f"\r{line}\033[K\n")
        sys.stdout.write("".join(buf))
        sys.stdout.flush()
        draw_state["printed"] = True

    if not tasks:
        _draw_all(force=True)
        for st in model_states:
            _append_log(args.log_file, f"[ OK ] {st['label']} 本地已就绪 -> {st['target_dir']}")
        return

    _draw_all(force=True)

    def _worker(model_idx: int, repo_id: str, rel: str, dest: Path, expected_size: int, init_part: int) -> None:
        dest.parent.mkdir(parents=True, exist_ok=True)
        part_path = dest.with_suffix(dest.suffix + ".part")
        url = (
            f"https://modelscope.cn/api/v1/models/{repo_id}/repo"
            f"?Revision=master&FilePath={urllib.parse.quote(rel)}"
        )
        counted = init_part
        last_err: Exception | None = None

        for attempt in range(1, MAX_RETRIES + 1):
            try:
                resume_from = part_path.stat().st_size if part_path.exists() else 0
                if expected_size > 0 and resume_from > expected_size:
                    part_path.unlink(missing_ok=True)
                    resume_from = 0

                if resume_from != counted:
                    with lock:
                        model_states[model_idx]["done"] += resume_from - counted
                        counted = resume_from
                        _draw_all(force=False)

                if expected_size > 0 and resume_from == expected_size:
                    part_path.replace(dest)
                    last_err = None
                    break

                req_headers = dict(HEADERS)
                if resume_from > 0:
                    req_headers["Range"] = f"bytes={resume_from}-"
                req = urllib.request.Request(url, headers=req_headers)

                with urllib.request.urlopen(req, timeout=60) as resp:
                    status = getattr(resp, "status", 200)
                    if resume_from > 0 and status != 206:
                        # 服务端不支持 Range 续传，回退为从头覆盖写入
                        with lock:
                            model_states[model_idx]["done"] -= counted
                            counted = 0
                            _draw_all(force=False)
                        file_mode = "wb"
                    else:
                        file_mode = "ab" if resume_from > 0 else "wb"

                    with part_path.open(file_mode) as out:
                        while True:
                            chunk = resp.read(CHUNK_BYTES)
                            if not chunk:
                                break
                            out.write(chunk)
                            n = len(chunk)
                            counted += n
                            with lock:
                                st = model_states[model_idx]
                                st["done"] += n
                                st["session"] += n
                                _draw_all(force=False)

                actual_size = part_path.stat().st_size if part_path.exists() else 0
                if expected_size > 0 and actual_size < expected_size:
                    raise OSError(f"连接提前中断 ({actual_size}/{expected_size} bytes)")

                part_path.replace(dest)
                last_err = None
                break
            except Exception as exc:
                last_err = exc
                if isinstance(exc, urllib.error.HTTPError) and exc.code == 416:
                    part_path.unlink(missing_ok=True)
                _append_log(
                    args.log_file,
                    f"[WARN] {repo_id}/{rel} 第 {attempt}/{MAX_RETRIES} 次下载中断: {exc}",
                )
                if attempt < MAX_RETRIES:
                    time.sleep(2 ** attempt)

        if last_err is not None:
            raise RuntimeError(f"{repo_id}/{rel} 重试 {MAX_RETRIES} 次后仍失败: {last_err}") from last_err

        with lock:
            st = model_states[model_idx]
            st["pending"] -= 1
            if st["pending"] == 0:
                st["done"] = st["total"]
                st["end_ts"] = time.monotonic()
            _draw_all(force=True)

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        futures = [pool.submit(_worker, *t) for t in tasks]
        for fut in as_completed(futures):
            fut.result()

    with lock:
        _draw_all(force=True)
    for st in model_states:
        _append_log(
            args.log_file,
            f"[ OK ] {st['label']} 下载完成 ({st['total'] / 1048576:.1f} MB) -> {st['target_dir']}",
        )


if __name__ == "__main__":
    main()
