"""CloudEmby Phase 3 three-stage scraping engine (NFO/rules -> LLM -> TMDB)."""

from cloudemby.scraper.config import (
    SCRAPER_SECRETS_KEY,
    ScraperRuntimeConfig,
    load_scraper_config,
    load_scraper_config_from_map,
    normalize_url_origin,
    upsert_system_settings,
)
from cloudemby.scraper.llm import (
    LlmError,
    LlmParseResult,
    OpenAICompatibleLlmClient,
    sanitize_prompt_path,
    validate_llm_base_url,
)
from cloudemby.scraper.merge import merge_media_items
from cloudemby.scraper.nfo import (
    MAX_NFO_BYTES,
    NfoSecurityError,
    ParsedNfoData,
    extract_explicit_tmdb_id,
    parse_nfo_bytes,
)
from cloudemby.scraper.service import (
    ScrapeItemOutcome,
    ScraperConfigError,
    ScraperConflictError,
    ScraperNotFoundError,
    ScraperService,
    compute_scrape_status,
)
from cloudemby.scraper.tmdb import (
    DEFAULT_TMDB_BASE_URL,
    TmdbCandidate,
    TmdbClient,
    TmdbEpisodeDetail,
    TmdbError,
    TmdbMovieDetail,
    TmdbSeasonDetail,
    TmdbSeriesDetail,
    build_tmdb_image_url,
    validate_tmdb_image_path,
)

__all__ = [
    "DEFAULT_TMDB_BASE_URL",
    "MAX_NFO_BYTES",
    "SCRAPER_SECRETS_KEY",
    "LlmError",
    "LlmParseResult",
    "NfoSecurityError",
    "OpenAICompatibleLlmClient",
    "ParsedNfoData",
    "ScrapeItemOutcome",
    "ScraperConfigError",
    "ScraperConflictError",
    "ScraperNotFoundError",
    "ScraperRuntimeConfig",
    "ScraperService",
    "TmdbCandidate",
    "TmdbClient",
    "TmdbEpisodeDetail",
    "TmdbError",
    "TmdbMovieDetail",
    "TmdbSeasonDetail",
    "TmdbSeriesDetail",
    "build_tmdb_image_url",
    "compute_scrape_status",
    "extract_explicit_tmdb_id",
    "load_scraper_config",
    "load_scraper_config_from_map",
    "merge_media_items",
    "normalize_url_origin",
    "parse_nfo_bytes",
    "sanitize_prompt_path",
    "upsert_system_settings",
    "validate_llm_base_url",
    "validate_tmdb_image_path",
]
