"""Runtime settings from environment variables. No network defaults, no cloud fallbacks."""
import os
from dataclasses import dataclass, field
from pathlib import Path


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


def _read_token() -> str:
    # Docker secret file wins over env var; never logged.
    path = os.environ.get("LM_API_TOKEN_FILE", "/run/secrets/lm_api_token")
    try:
        return Path(path).read_text(encoding="utf-8").strip()
    except OSError:
        return os.environ.get("LM_API_TOKEN", "").strip()


@dataclass(frozen=True)
class Settings:
    data_dir: Path = Path(_env("RAG_DATA_DIR", "/data"))
    sources_dir: Path = Path(_env("RAG_SOURCES_DIR", "/sources"))
    llm_base_url: str = _env("LLM_BASE_URL", "http://gateway:1234/v1")
    llm_model: str = _env("LLM_MODEL", "qwen/qwen3.5-9b")
    embed_model: str = _env("EMBED_MODEL", "text-embedding-qwen3-embedding-0.6b")
    embed_query_instruction: str = _env(
        "EMBED_QUERY_INSTRUCTION",
        "Instruct: Given a search query, retrieve relevant passages that answer the query\nQuery: ",
    )
    llm_context_tokens: int = int(_env("LLM_CONTEXT_TOKENS", "4096"))
    llm_max_answer_tokens: int = int(_env("LLM_MAX_ANSWER_TOKENS", "900"))
    llm_temperature: float = float(_env("LLM_TEMPERATURE", "0.2"))
    llm_timeout_s: float = float(_env("LLM_TIMEOUT_S", "300"))
    chunk_tokens: int = int(_env("CHUNK_TOKENS", "500"))
    chunk_overlap: int = int(_env("CHUNK_OVERLAP", "60"))
    embed_batch: int = int(_env("EMBED_BATCH", "16"))
    scan_interval_s: int = int(_env("SCAN_INTERVAL_S", "300"))
    max_file_mb: float = float(_env("MAX_FILE_MB", "50"))
    parse_timeout_s: float = float(_env("PARSE_TIMEOUT_S", "120"))      # max time without progress (per page/slide)
    parse_max_s: float = float(_env("PARSE_MAX_S", "1800"))             # max total time per file (long scanned PDFs)
    parse_max_mem_mb: int = int(_env("PARSE_MAX_MEM_MB", "1536"))       # address-space limit of the parser process
    ocr_langs: str = _env("OCR_LANGS", "ara+eng+fra")
    candidates: int = int(_env("RETRIEVAL_CANDIDATES", "30"))
    top_k: int = int(_env("RETRIEVAL_TOP_K", "8"))
    min_dense_score: float = float(_env("MIN_DENSE_SCORE", "0.45"))
    # Reranker: "mlateon" (CPU, ONNX, weights from scripts/setup/get-models.ps1) or "off".
    reranker: str = _env("RERANKER", "off")
    rerank_enabled: bool = _env("RERANK_ENABLED", "1").lower() not in ("0", "false", "off", "no")
    rerank_model_dir: Path = Path(_env("RERANK_MODEL_DIR", "/models/mlateon"))
    rerank_model_file: str = _env("RERANK_MODEL_FILE", "model_int8.onnx")
    rerank_candidates: int = int(_env("RERANK_CANDIDATES", "20"))
    rerank_doc_tokens: int = int(_env("RERANK_DOC_TOKENS", "1024"))
    rerank_threads: int = int(_env("RERANK_THREADS", "2"))
    lm_api_token: str = field(default_factory=_read_token, repr=False)

    @property
    def uploads_dir(self) -> Path:
        """Browser uploads live on the app's own volume (writable); approved folders stay read-only mounts."""
        return self.data_dir / "uploads"


settings = Settings()

# Runtime-tunable from the Settings page (stored in SQLite, override .env). Deliberately only tuning knobs:
# model names, endpoints, paths, the API token and safety limits stay .env-only, so a browser page can never
# redirect traffic, change what is read, or loosen the parser sandbox.
KNOBS: dict[str, tuple[type, float | None, float | None, str]] = {
    "top_k": (int, 1, 20, "Evidence passages given to the model per question"),
    "candidates": (int, 5, 200, "Candidates fetched from each of keyword and semantic search"),
    "rerank_enabled": (bool, None, None, "Rerank with mLateOn (needs the model files)"),
    "rerank_candidates": (int, 1, 50, "Fused candidates the reranker scores"),
    "min_dense_score": (float, 0.0, 1.0, "Minimum cosine for a semantic-only match to count as evidence"),
    "scan_interval_s": (int, 30, 86400, "Seconds between automatic folder scans"),
    "llm_max_answer_tokens": (int, 64, 4096, "Maximum answer length in tokens"),
    "llm_temperature": (float, 0.0, 1.5, "Answer randomness (0 = most deterministic)"),
}


def validate_knobs(values: dict, base: Settings) -> dict:
    """Return cleaned overrides or raise ValueError naming the bad field."""
    out = {}
    for k, v in values.items():
        if k not in KNOBS:
            raise ValueError(f"{k}: not a runtime setting")
        typ, lo, hi, _ = KNOBS[k]
        if typ is bool:
            if not isinstance(v, bool):
                raise ValueError(f"{k}: must be true or false")
        else:
            if isinstance(v, bool) or not isinstance(v, (int, float)) or (typ is int and float(v) != int(v)):
                raise ValueError(f"{k}: must be a {'whole number' if typ is int else 'number'}")
            v = typ(v)
            if not lo <= v <= hi:
                raise ValueError(f"{k}: must be between {lo:g} and {hi:g}")
        out[k] = v
    answer = out.get("llm_max_answer_tokens", base.llm_max_answer_tokens)
    if answer > base.llm_context_tokens - 1024:
        raise ValueError(f"llm_max_answer_tokens: must leave 1024 tokens of the {base.llm_context_tokens}-token context for evidence")
    return out
