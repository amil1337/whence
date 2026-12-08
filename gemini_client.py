import logging
import os
import threading
import time

from google import genai
from google.genai import errors, types

logger = logging.getLogger(__name__)

DEFAULT_MODEL = "gemini-3.5-flash-lite"
DEFAULT_FALLBACK_MODELS = ("gemini-2.5-flash-lite", "gemini-2.5-flash")
RETRY_DELAYS = (3.0, 8.0, 15.0)
MIN_CALL_INTERVAL = float(os.getenv("GEMINI_MIN_INTERVAL_SECONDS", "0.6"))

_PACE_LOCK = threading.Lock()
_LAST_CALL_AT = 0.0


def _split_csv(value):
    return [item.strip() for item in (value or "").split(",") if item.strip()]


def get_api_keys(primary_key=None):
    """Return ordered, deduplicated Gemini API keys from primary_key + env fallbacks."""
    keys = []
    if primary_key:
        keys.extend(_split_csv(primary_key))
    keys.extend(_split_csv(os.getenv("GEMINI_API_KEY", "")))
    keys.extend(_split_csv(os.getenv("GEMINI_API_FALLBACK_KEYS", "")))
    seen = set()
    ordered = []
    for key in keys:
        if key not in seen:
            seen.add(key)
            ordered.append(key)
    return ordered


def get_model_chain(primary_model=DEFAULT_MODEL):
    raw_fallbacks = os.getenv("GEMINI_FALLBACK_MODELS", "").strip()
    fallbacks = tuple(_split_csv(raw_fallbacks)) if raw_fallbacks else DEFAULT_FALLBACK_MODELS
    chain = [primary_model]
    for model in fallbacks:
        if model not in chain:
            chain.append(model)
    return tuple(chain)


def _sleep_cancellable(seconds, cancelled=None):
    if seconds <= 0:
        return True
    deadline = time.monotonic() + seconds
    while True:
        if cancelled is not None and cancelled.is_set():
            return False
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return True
        time.sleep(min(0.2, remaining))


def _pace_request(cancelled=None):
    global _LAST_CALL_AT
    interval = MIN_CALL_INTERVAL
    if interval <= 0:
        return True
    with _PACE_LOCK:
        now = time.monotonic()
        wait_for = interval - (now - _LAST_CALL_AT)
        if wait_for > 0:
            if not _sleep_cancellable(wait_for, cancelled):
                return False
        _LAST_CALL_AT = time.monotonic()
    return True


def generate_content_resilient(
    *,
    api_key,
    primary_model,
    contents,
    config,
    timeout_ms=30_000,
    cancelled=None,
    progress=None,
    client_cls=None,
    on_cancel=None,
):
    """Call Gemini with pacing, backup key rotation, fallback models, and 429/503 backoff."""
    client_factory = client_cls or genai.Client
    keys = get_api_keys(api_key)
    if not keys:
        keys = [api_key]
    models = get_model_chain(primary_model)
    http_options = types.HttpOptions(
        timeout=timeout_ms,
        retry_options=types.HttpRetryOptions(attempts=2, initial_delay=0.8, max_delay=3.0),
    )

    last_error = None
    total_rounds = len(RETRY_DELAYS) + 1
    for round_index in range(total_rounds):
        saw_retriable = False
        for model_index, model_name in enumerate(models):
            for key_index, key in enumerate(keys):
                if cancelled is not None and cancelled.is_set():
                    if on_cancel:
                        on_cancel()
                    return None
                if not _pace_request(cancelled):
                    if on_cancel:
                        on_cancel()
                    return None
                try:
                    with client_factory(api_key=key, vertexai=False, http_options=http_options) as client:
                        if cancelled is not None and cancelled.is_set():
                            if on_cancel:
                                on_cancel()
                            return None
                        return client.models.generate_content(
                            model=model_name,
                            contents=contents,
                            config=config,
                        )
                except errors.APIError as exc:
                    last_error = exc
                    if exc.code in (429, 503):
                        saw_retriable = True
                        logger.warning(
                            "Gemini HTTP %s on model=%s key#%d (round %d/%d)",
                            exc.code, model_name, key_index + 1, round_index + 1, total_rounds,
                        )
                        continue
                    if exc.code == 404 and model_index < len(models) - 1:
                        logger.warning("Gemini model=%s unavailable (404); trying fallback model", model_name)
                        break
                    if exc.code in (401, 403) and key_index < len(keys) - 1:
                        logger.warning("Gemini key#%d rejected (%s); trying backup key", key_index + 1, exc.code)
                        continue
                    raise

        if not saw_retriable or round_index >= len(RETRY_DELAYS):
            break
        delay = RETRY_DELAYS[round_index]
        if progress:
            progress(f"Gemini rate limit reached. Retrying in {int(delay)}s…")
        if not _sleep_cancellable(delay, cancelled):
            if on_cancel:
                on_cancel()
            return None

    if last_error is not None:
        raise last_error
    raise RuntimeError("Gemini request failed without an error.")
