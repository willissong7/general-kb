"""Chinese sparse vectorizer with optional domain user dictionary for Qdrant hybrid search."""

from collections import Counter
from pathlib import Path
import re
import zlib
import jieba

from kb_common.app_config import get_server_config

_STOPWORDS = frozenset({
    "的", "了", "在", "是", "我", "有", "和", "就", "不", "人", "都", "一", "一个",
    "上", "也", "很", "到", "说", "要", "去", "你", "会", "着", "没有", "看", "好",
    "自己", "这", "那", "吗", "呢", "吧", "啊", "哦", "呀", "如果", "因为", "所以",
    "但是", "而且", "或者", "以及", "可以", "应该", "需要", "什么", "怎么", "为什么",
    "the", "a", "an", "and", "or", "in", "on", "of", "to", "is", "are",
})

_VALID_TOKEN_RE = re.compile(r"^[\u4e00-\u9fa5a-zA-Z0-9]+$")
_LOADED_DICTS: set[str] = set()


def load_jieba_dict(dict_path: Path | None = None) -> None:
    """Load optional domain user dictionary into jieba once; gracefully skip if missing or empty."""
    candidates: list[Path] = []
    if dict_path is not None:
        candidates.append(Path(dict_path))
    else:
        configured_path: Path | None = None
        try:
            cfg_str = get_server_config().storage.jieba_dict_path
            if cfg_str:
                configured_path = Path(cfg_str)
        except Exception:
            configured_path = None

        if configured_path is not None:
            candidates.append(configured_path)
            norm = str(configured_path).replace("\\", "/")
            if norm.startswith("/app/"):
                repo_root = Path(__file__).resolve().parents[2]
                candidates.append(repo_root / norm[len("/app/"):])
        else:
            candidates.append(Path("/app/data/server/runtime_jieba_dict.txt"))
            candidates.append(Path.cwd() / "data" / "server" / "runtime_jieba_dict.txt")

    for path in candidates:
        if path.is_file() and path.stat().st_size > 0:
            resolved = str(path.resolve())
            if resolved not in _LOADED_DICTS:
                jieba.load_userdict(resolved)
                _LOADED_DICTS.add(resolved)
            return


def reload_jieba_dict_from_text(dict_text: str, runtime_path: Path | None = None) -> None:
    """Persist online jieba user dictionary text and hot-reload into jieba immediately."""
    cleaned = (dict_text or "").strip()
    if not cleaned:
        return
    if runtime_path is None:
        runtime_path = Path("/app/data/server/runtime_jieba_dict.txt")
        if not runtime_path.parent.exists():
            runtime_path = Path.cwd() / "data" / "server" / "runtime_jieba_dict.txt"
    runtime_path.parent.mkdir(parents=True, exist_ok=True)
    runtime_path.write_text(cleaned + "\n", encoding="utf-8")
    resolved = str(runtime_path.resolve())
    jieba.load_userdict(resolved)
    _LOADED_DICTS.add(resolved)


def load_pediatric_dict(dict_path: Path | None = None) -> None:
    """Backward-compatible alias for load_jieba_dict."""
    load_jieba_dict(dict_path=dict_path)


def _token_to_index(token: str) -> int:
    """Map token deterministically to a 31-bit non-negative integer."""
    return zlib.crc32(token.encode("utf-8")) & 0x7FFFFFFF


def tokenize_zh(text: str, dict_path: Path | None = None) -> list[str]:
    """Segment Chinese/English text into normalized tokens using optional domain dictionary."""
    if not text:
        return []
    load_jieba_dict(dict_path)

    tokens: list[str] = []
    for raw in jieba.cut_for_search(text):
        tok = raw.strip().lower()
        if not tok or tok in _STOPWORDS:
            continue
        if not _VALID_TOKEN_RE.match(tok):
            continue
        if len(tok) == 1 and tok.isascii() and tok.isalpha():
            continue
        tokens.append(tok)
    return tokens


def build_sparse_vectors(
    texts: list[str],
    dict_path: Path | None = None,
) -> tuple[list[list[int]], list[list[float]]]:
    """Compute LlamaIndex-compatible (indices_list, values_list) for Qdrant IDF sparse vectors."""
    all_indices: list[list[int]] = []
    all_values: list[list[float]] = []

    for text in texts:
        tokens = tokenize_zh(text, dict_path=dict_path)
        if not tokens:
            all_indices.append([])
            all_values.append([])
            continue

        counts = Counter(tokens)
        index_weights: dict[int, float] = {}
        for tok, freq in counts.items():
            idx = _token_to_index(tok)
            index_weights[idx] = index_weights.get(idx, 0.0) + float(freq)

        sorted_items = sorted(index_weights.items(), key=lambda item: item[0])
        all_indices.append([idx for idx, _ in sorted_items])
        all_values.append([val for _, val in sorted_items])

    return all_indices, all_values
