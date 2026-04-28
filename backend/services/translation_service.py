"""
ChainGuard AI — Translation Service
--------------------------------------
Wraps Google Cloud Translate v2 API for translating disruption summaries,
dashboard labels, and arbitrary text into supported target languages.

Fallback strategy
-----------------
If the Translate client cannot be initialised (missing credentials,
missing package, etc.) every public method returns the original text
unchanged.  This is the correct behaviour for a translation layer —
untranslated content is always preferable to a crash.

Caching
-------
A simple ``dict``-based in-memory cache keyed on
``hash(text + target_language)`` eliminates redundant API calls for
repeated UI labels and frequently requested phrases.  The cache is
unbounded but in practice stays small because the set of UI labels and
short disruption summaries is finite.

Threading model
---------------
``google-cloud-translate`` v2 exposes a synchronous client.  Every call
is dispatched to the default ``ThreadPoolExecutor`` via
``asyncio.get_event_loop().run_in_executor`` so the FastAPI event loop
is never blocked.
"""

from __future__ import annotations

import asyncio
import logging
from functools import partial
from typing import Any, Dict, List, Optional

logger = logging.getLogger("chainguard.translation")

# --------------------------------------------------------------------------- #
# TranslationService                                                           #
# --------------------------------------------------------------------------- #


class TranslationService:
    """
    Supply-chain text translation using Google Cloud Translate v2.

    Attributes
    ----------
    SUPPORTED_LANGUAGES : dict
        Maps ISO 639-1 language code → human-readable name for every
        language the dashboard exposes to end users.
    _client : translate.Client or None
        Live Cloud Translate v2 synchronous client.  ``None`` in fallback.
    _available : bool
        ``True`` when the live client was successfully initialised.
    _cache : dict
        ``{cache_key: translated_string}`` in-memory translation cache.
    """

    SUPPORTED_LANGUAGES: Dict[str, str] = {
        "en": "English",
        "es": "Spanish",
        "fr": "French",
        "de": "German",
        "zh": "Chinese",
        "ja": "Japanese",
        "ar": "Arabic",
        "pt": "Portuguese",
        "ko": "Korean",
        "hi": "Hindi",
    }

    def __init__(self) -> None:
        self._client: Optional[Any] = None
        self._available: bool = False
        self._cache: Dict[int, str] = {}
        self._init_client()

    # ------------------------------------------------------------------ #
    # Initialisation                                                       #
    # ------------------------------------------------------------------ #

    def _init_client(self) -> None:
        """
        Attempt to construct the Cloud Translate v2 synchronous client.

        Falls back silently to pass-through mode on any failure.
        """
        try:
            from config import settings  # type: ignore[import]

            if not settings.gcp_configured:
                logger.warning(
                    "TranslationService: GCP credentials not configured "
                    "(GOOGLE_CLOUD_PROJECT or GOOGLE_APPLICATION_CREDENTIALS "
                    "is empty). Running in pass-through mode — text will not "
                    "be translated."
                )
                return

            from google.cloud import translate_v2 as translate  # type: ignore[import]

            self._client = translate.Client()
            self._available = True
            logger.info(
                "TranslationService: Cloud Translate v2 client initialised."
            )

        except ImportError:
            logger.warning(
                "TranslationService: google-cloud-translate is not installed. "
                "Running in pass-through mode."
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "TranslationService: client initialisation failed (%s: %s). "
                "Running in pass-through mode.",
                type(exc).__name__,
                exc,
            )

    # ------------------------------------------------------------------ #
    # Cache helpers                                                        #
    # ------------------------------------------------------------------ #

    @staticmethod
    def _cache_key(text: str, target_language: str) -> int:
        """
        Compute a stable integer cache key from text + language code.

        Using the built-in ``hash()`` of a tuple is fast, collision-resistant
        enough for an in-process cache, and avoids importing hashlib.

        Parameters
        ----------
        text : str
        target_language : str

        Returns
        -------
        int
        """
        return hash((text, target_language.lower()))

    def _cache_get(self, text: str, target_language: str) -> Optional[str]:
        """Return the cached translation or ``None`` on a miss."""
        return self._cache.get(self._cache_key(text, target_language))

    def _cache_set(self, text: str, target_language: str, translation: str) -> None:
        """Store *translation* in the cache."""
        self._cache[self._cache_key(text, target_language)] = translation

    # ------------------------------------------------------------------ #
    # Internal sync wrapper                                                #
    # ------------------------------------------------------------------ #

    async def _run_sync(self, fn: Any, *args: Any, **kwargs: Any) -> Any:
        """
        Run a synchronous callable in the default thread-pool executor so
        the FastAPI event loop is not blocked.

        Parameters
        ----------
        fn : callable
            Synchronous function to execute.
        *args, **kwargs :
            Forwarded to *fn*.

        Returns
        -------
        Any
            Whatever *fn* returns.
        """
        loop = asyncio.get_event_loop()
        if kwargs:
            fn = partial(fn, **kwargs)
        return await loop.run_in_executor(None, fn, *args)

    # ------------------------------------------------------------------ #
    # Public API                                                           #
    # ------------------------------------------------------------------ #

    async def translate_text(
        self, text: str, target_language: str
    ) -> str:
        """
        Translate *text* into *target_language*.

        Short-circuits without any API call when:
        * ``target_language`` is ``"en"`` (English is the system language).
        * *text* is empty or whitespace-only.
        * The translation is already in the cache.
        * The service is running in pass-through mode.

        Parameters
        ----------
        text : str
            Source text to translate.  May be any length; the API handles
            large bodies internally.
        target_language : str
            ISO 639-1 language code, e.g. ``"de"`` for German.

        Returns
        -------
        str
            Translated text, or the original *text* if translation is
            unavailable or not required.
        """
        # ── Fast-exit conditions ─────────────────────────────────────────
        if not text or not text.strip():
            return text

        target_language = target_language.lower().strip()

        if target_language == "en":
            logger.debug(
                "translate_text: target is 'en' — skipping translation."
            )
            return text

        if target_language not in self.SUPPORTED_LANGUAGES:
            logger.warning(
                "translate_text: unsupported target_language='%s' — "
                "returning original text.",
                target_language,
            )
            return text

        # ── Cache lookup ─────────────────────────────────────────────────
        cached = self._cache_get(text, target_language)
        if cached is not None:
            logger.debug(
                "translate_text: cache hit — target=%s  length=%d",
                target_language, len(text),
            )
            return cached

        # ── Pass-through (no credentials) ────────────────────────────────
        if not self._available:
            logger.debug(
                "translate_text: client unavailable — returning original."
            )
            return text

        # ── Live API call ────────────────────────────────────────────────
        try:
            result = await self._run_sync(
                self._client.translate,
                text,
                target_language=target_language,
            )
            translated: str = result.get("translatedText", text)

            self._cache_set(text, target_language, translated)
            logger.debug(
                "translate_text: translated — target=%s  "
                "src_length=%d  tgt_length=%d",
                target_language, len(text), len(translated),
            )
            return translated

        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "translate_text: API call failed (%s: %s) — "
                "returning original text.",
                type(exc).__name__,
                exc,
            )
            return text

    async def translate_disruption(
        self, disruption: Dict[str, Any], target_lang: str
    ) -> Dict[str, Any]:
        """
        Translate the human-readable text fields of a disruption dict.

        Only the ``"title"`` and ``"summary"`` fields are translated.
        Every other field (IDs, numbers, enums, lists) is copied
        unchanged into the returned dict.

        Parameters
        ----------
        disruption : dict
            Disruption event dict (must conform to the ``DisruptionEvent``
            Pydantic schema, but this method accepts plain dicts).
        target_lang : str
            ISO 639-1 language code for the target language.

        Returns
        -------
        dict
            Shallow copy of *disruption* with ``title`` and ``summary``
            replaced by their translations.  The original dict is not
            mutated.
        """
        # Shallow copy so we never mutate the caller's dict
        translated_disruption: Dict[str, Any] = dict(disruption)

        if target_lang == "en":
            return translated_disruption

        # Fields to translate — all other fields are left as-is
        _TEXT_FIELDS = ("title", "summary")

        for field in _TEXT_FIELDS:
            original_value = disruption.get(field)
            if isinstance(original_value, str) and original_value.strip():
                translated_value = await self.translate_text(
                    original_value, target_lang
                )
                translated_disruption[field] = translated_value
                logger.debug(
                    "translate_disruption: field='%s'  target=%s  "
                    "src=%d chars  tgt=%d chars",
                    field, target_lang,
                    len(original_value), len(translated_value),
                )

        return translated_disruption

    async def translate_dashboard_labels(
        self, labels: List[str], target_lang: str
    ) -> Dict[str, str]:
        """
        Translate a list of UI label strings into *target_lang*.

        Optimised for efficiency:
        * Labels already in the cache are resolved without any API call.
        * All remaining labels are sent as a **single batch request** to
          minimise round-trips to the Translation API.

        Parameters
        ----------
        labels : list of str
            Dashboard label strings, e.g.
            ``["Active Disruptions", "Immunity Score", "Revenue at Risk"]``.
        target_lang : str
            ISO 639-1 language code.

        Returns
        -------
        dict
            ``{original_label: translated_label}`` for every label in
            *labels*.  When translation is unavailable the original label
            is used as both key and value.
        """
        if not labels:
            return {}

        # Short-circuit for English (no translation needed)
        if target_lang == "en":
            return {label: label for label in labels}

        # ── Separate cache hits from misses ──────────────────────────────
        result: Dict[str, str] = {}
        to_translate: List[str] = []

        for label in labels:
            cached = self._cache_get(label, target_lang)
            if cached is not None:
                result[label] = cached
            else:
                to_translate.append(label)

        logger.debug(
            "translate_dashboard_labels: target=%s  total=%d  "
            "cached=%d  to_translate=%d",
            target_lang, len(labels),
            len(labels) - len(to_translate), len(to_translate),
        )

        if not to_translate:
            return result

        # ── Pass-through when client is unavailable ──────────────────────
        if not self._available:
            for label in to_translate:
                result[label] = label
            return result

        # ── Single batch API call ────────────────────────────────────────
        try:
            batch_result = await self._run_sync(
                self._client.translate,
                to_translate,
                target_language=target_lang,
            )

            # The v2 API returns a list when the input is a list,
            # or a single dict when the input is a single string.
            if isinstance(batch_result, dict):
                batch_result = [batch_result]

            for original, api_item in zip(to_translate, batch_result):
                translated = api_item.get("translatedText", original)
                self._cache_set(original, target_lang, translated)
                result[original] = translated

            logger.info(
                "translate_dashboard_labels: translated %d labels to '%s'.",
                len(to_translate), target_lang,
            )

        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "translate_dashboard_labels: batch API call failed (%s: %s). "
                "Returning original labels for untranslated items.",
                type(exc).__name__,
                exc,
            )
            # Fill in originals for any label that was not yet resolved
            for label in to_translate:
                if label not in result:
                    result[label] = label

        return result

    def get_supported_languages(self) -> List[Dict[str, str]]:
        """
        Return the list of language options for the dashboard language picker.

        Returns
        -------
        list of dict
            Each entry: ``{"code": "de", "name": "German"}``, sorted
            alphabetically by language name.
        """
        return sorted(
            [
                {"code": code, "name": name}
                for code, name in self.SUPPORTED_LANGUAGES.items()
            ],
            key=lambda x: x["name"],
        )

    def clear_cache(self) -> int:
        """
        Evict all entries from the in-memory translation cache.

        Useful after a seed-data reload when label strings may have changed.

        Returns
        -------
        int
            Number of cache entries that were cleared.
        """
        count = len(self._cache)
        self._cache.clear()
        logger.info("TranslationService.clear_cache: cleared %d entries.", count)
        return count

    @property
    def cache_size(self) -> int:
        """Current number of entries in the translation cache."""
        return len(self._cache)


# --------------------------------------------------------------------------- #
# Module-level singleton                                                        #
# --------------------------------------------------------------------------- #

translation_service: TranslationService = TranslationService()
"""
Process-lifetime translation service instance.

Import and use everywhere::

    from services.translation_service import translation_service

    german_summary = await translation_service.translate_text(
        text=disruption["summary"],
        target_language="de",
    )
"""