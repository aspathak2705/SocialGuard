import asyncio
import csv
import io
import logging
import re
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from app.collectors.orchestrator import default_orchestrator
from app.ml.feature_builder import extract_features_from_observations
from app.ml.model_service import model_service
from app.pipeline.service import pipeline_service
from app.schemas.account import AccountTarget, sanitize_and_validate_target
from app.schemas.collection import CollectorSource
from app.schemas.pipeline import (
    CanonicalObservation,
    FieldAvailabilityStatus,
    FieldValueMetadata,
    ObservationType,
)

logger = logging.getLogger("socialguard.csv_batch")

MAX_CSV_ROWS = 100

# Flexible header aliases (normalized lowercase alphanumeric/underscore)
_COLUMN_ALIASES: Dict[str, Tuple[str, ...]] = {
    "target": ("username", "user_name", "handle", "account", "profile", "profile_url", "instagram_url", "url", "target", "ig_handle"),
    "full_name": ("full_name", "fullname", "name", "display_name"),
    "biography": ("biography", "bio", "description", "about"),
    "posts_count": ("posts_count", "posts", "post_count", "num_posts", "media_count", "mediacount"),
    "followers_count": ("followers_count", "followers", "follower_count", "num_followers"),
    "following_count": ("following_count", "following", "follows", "followees", "num_following"),
    "has_profile_pic": ("has_profile_pic", "profile_pic", "has_avatar", "avatar"),
    "external_url": ("external_url", "website", "bio_link", "external_link", "link"),
    "is_private": ("is_private", "private", "account_private"),
    "is_verified": ("is_verified", "verified"),
}


def _norm_col(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.strip().lower()).strip("_")


def _parse_int(val: Any) -> Optional[int]:
    if val is None:
        return None
    s = str(val).strip().replace(",", "")
    if not s or s.lower() in ("null", "none", "nan", "n/a", "-"):
        return None
    mult = 1
    upper = s.upper()
    if upper.endswith("K"):
        mult = 1_000
        s = s[:-1]
    elif upper.endswith("M"):
        mult = 1_000_000
        s = s[:-1]
    elif upper.endswith("B"):
        mult = 1_000_000_000
        s = s[:-1]
    try:
        parsed = int(float(s) * mult)
        return parsed if parsed >= 0 else None
    except ValueError:
        return None


def _parse_bool(val: Any) -> Optional[bool]:
    if val is None:
        return None
    s = str(val).strip().lower()
    if not s or s in ("null", "none", "nan", "n/a", "-"):
        return None
    if s in ("1", "true", "yes", "y", "private", "present"):
        return True
    if s in ("0", "false", "no", "n", "public", "absent"):
        return False
    return None


def _parse_str(val: Any) -> Optional[str]:
    if val is None:
        return None
    s = str(val).strip()
    if not s or s.lower() in ("null", "none", "nan", "n/a", "-"):
        return None
    return s


def map_csv_headers(fieldnames: List[str]) -> Dict[str, str]:
    """Maps canonical field keys to the actual CSV column header names."""
    norm_to_orig = {_norm_col(h): h for h in fieldnames if h and h.strip()}
    mapping: Dict[str, str] = {}
    for canonical_key, aliases in _COLUMN_ALIASES.items():
        for alias in aliases:
            if alias in norm_to_orig:
                mapping[canonical_key] = norm_to_orig[alias]
                break
    return mapping


def build_csv_observation(username: str, row: Dict[str, Any], col_map: Dict[str, str]) -> Optional[CanonicalObservation]:
    """Converts extra CSV columns into a CanonicalObservation if any profile fields are present."""
    full_name = _parse_str(row.get(col_map["full_name"])) if "full_name" in col_map else None
    biography = _parse_str(row.get(col_map["biography"])) if "biography" in col_map else None
    posts = _parse_int(row.get(col_map["posts_count"])) if "posts_count" in col_map else None
    followers = _parse_int(row.get(col_map["followers_count"])) if "followers_count" in col_map else None
    following = _parse_int(row.get(col_map["following_count"])) if "following_count" in col_map else None
    has_pic = _parse_bool(row.get(col_map["has_profile_pic"])) if "has_profile_pic" in col_map else None
    ext_url = _parse_str(row.get(col_map["external_url"])) if "external_url" in col_map else None
    is_private = _parse_bool(row.get(col_map["is_private"])) if "is_private" in col_map else None
    is_verified = _parse_bool(row.get(col_map["is_verified"])) if "is_verified" in col_map else None

    has_any = any(
        v is not None
        for v in (full_name, biography, posts, followers, following, has_pic, ext_url, is_private, is_verified)
    )
    if not has_any:
        return None

    now = datetime.now(timezone.utc)
    raw_fields = {
        "full_name": full_name,
        "biography": biography,
        "is_private": is_private,
        "is_verified": is_verified,
        "posts_count": posts,
        "followers_count": followers,
        "following_count": following,
        "has_profile_pic": has_pic,
        "external_url": ext_url,
    }
    meta = {
        k: FieldValueMetadata(
            field_name=k,
            status=FieldAvailabilityStatus.OBSERVED if v is not None else FieldAvailabilityStatus.NOT_RETURNED,
            raw_value=v,
        )
        for k, v in raw_fields.items()
    }

    return CanonicalObservation(
        observation_id=f"obs-csv-{uuid.uuid4().hex[:10]}",
        observation_type=ObservationType.PROFILE,
        target_username=username,
        source=CollectorSource.CSV_IMPORT,
        observation_timestamp=now,
        normalization_timestamp=now,
        full_name=full_name,
        biography=biography,
        is_private=is_private,
        is_verified=is_verified,
        posts_count=posts,
        followers_count=followers,
        following_count=following,
        has_profile_pic=has_pic,
        external_url=ext_url,
        field_metadata=meta,
    )


def _detect_discrepancies(
    live_obs: List[CanonicalObservation],
    csv_obs: Optional[CanonicalObservation],
) -> List[str]:
    """Flags significant differences between CSV-supplied counts and live-collected counts."""
    if not csv_obs or not live_obs:
        return []
    discrepancies: List[str] = []
    for field, label in [
        ("followers_count", "Followers"),
        ("following_count", "Following"),
        ("posts_count", "Posts"),
    ]:
        csv_val = getattr(csv_obs, field, None)
        live_val = next((getattr(o, field, None) for o in live_obs if getattr(o, field, None) is not None), None)
        if csv_val is not None and live_val is not None:
            diff = abs(live_val - csv_val)
            baseline = max(live_val, csv_val, 1)
            if diff / baseline > 0.25 and diff > 5:
                discrepancies.append(f"{label}: CSV={csv_val} vs Live={live_val}")
    return discrepancies


async def process_csv_batch(
    csv_bytes: bytes,
    enrich_live: bool = True,
) -> Dict[str, Any]:
    """Parses a flexible CSV file, optionally enriches with live collectors, and predicts fake vs genuine."""
    start_time = time.perf_counter()
    batch_id = f"batch-{uuid.uuid4().hex[:12]}"

    text = csv_bytes.decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise ValueError("CSV file is empty or missing a header row.")

    col_map = map_csv_headers(list(reader.fieldnames))
    if "target" not in col_map:
        raise ValueError(
            "CSV must include a username or profile URL column "
            "(e.g. 'username', 'handle', 'profile_url', or 'url')."
        )

    rows = list(reader)
    if not rows:
        raise ValueError("CSV file contains headers but zero data rows.")
    if len(rows) > MAX_CSV_ROWS:
        raise ValueError(f"CSV exceeds maximum batch limit of {MAX_CSV_ROWS} rows (received {len(rows)}).")

    semaphore = asyncio.Semaphore(3)

    async def _process_row(idx: int, row: Dict[str, Any]) -> Dict[str, Any]:
        raw_target = str(row.get(col_map["target"]) or "").strip()
        try:
            username, canonical_url, input_type = sanitize_and_validate_target(raw_target)
        except ValueError as e:
            return {
                "row_index": idx,
                "original_input": raw_target,
                "username": raw_target or f"row_{idx}",
                "status": "invalid_target",
                "predicted_class": None,
                "fake_probability": None,
                "feature_coverage_ratio": 0.0,
                "sources_used": [],
                "discrepancies": [],
                "top_drivers": [],
                "summary": str(e),
                "missing_features": [],
            }

        csv_obs = build_csv_observation(username, row, col_map)
        live_obs: List[CanonicalObservation] = []

        if enrich_live:
            async with semaphore:
                try:
                    target_obj = AccountTarget(
                        original_input=raw_target,
                        normalized_username=username,
                        canonical_profile_url=canonical_url,
                        input_type=input_type,
                    )
                    col_res = await asyncio.wait_for(
                        default_orchestrator.execute_collection(target=target_obj),
                        timeout=20.0,
                    )
                    unified_run = pipeline_service.process_acquisition_result(col_res)
                    live_obs = unified_run.canonical_observations
                except Exception as exc:
                    logger.warning(f"Batch live enrichment failed for @{username}: {exc}")

        # Prioritize live observations first, then CSV-supplied fields for any unobserved signals
        combined_obs: List[CanonicalObservation] = list(live_obs)
        if csv_obs is not None:
            combined_obs.append(csv_obs)

        discrepancies = _detect_discrepancies(live_obs, csv_obs)
        sources_used = list(
            dict.fromkeys(
                o.source.value if hasattr(o.source, "value") else str(o.source)
                for o in combined_obs
                if any(
                    getattr(o, f, None) is not None
                    for f in ("posts_count", "followers_count", "following_count", "has_profile_pic", "biography", "external_url", "is_private", "full_name")
                )
            )
        )

        feature_result = extract_features_from_observations(username=username, observations=combined_obs)
        if not combined_obs or feature_result.coverage_ratio < 0.50:
            return {
                "row_index": idx,
                "original_input": raw_target,
                "username": username,
                "status": "insufficient_evidence",
                "predicted_class": None,
                "fake_probability": None,
                "feature_coverage_ratio": round(feature_result.coverage_ratio, 2),
                "sources_used": sources_used,
                "discrepancies": discrepancies,
                "top_drivers": [],
                "summary": (
                    f"Insufficient observation coverage ({feature_result.coverage_ratio * 100:.0f}%). "
                    f"Missing: {', '.join(feature_result.missing_features)}."
                ),
                "missing_features": feature_result.missing_features,
            }

        req_id = f"pred-csv-{uuid.uuid4().hex[:10]}"
        assessment = model_service.predict(
            request_id=req_id,
            username=username,
            feature_result=feature_result,
            processing_time_ms=0.0,
        )
        return {
            "row_index": idx,
            "original_input": raw_target,
            "username": username,
            "status": "predicted",
            "predicted_class": assessment.predicted_class,
            "fake_probability": assessment.fake_probability,
            "feature_coverage_ratio": assessment.feature_coverage_ratio,
            "sources_used": sources_used,
            "discrepancies": discrepancies,
            "top_drivers": assessment.explanation.top_drivers,
            "summary": assessment.explanation.summary,
            "missing_features": assessment.missing_features,
            "observed_counts": {
                "posts": feature_result.features.get("posts"),
                "followers": feature_result.features.get("followers"),
                "follows": feature_result.features.get("follows"),
            },
        }

    row_results = await asyncio.gather(*[_process_row(i + 1, r) for i, r in enumerate(rows)])
    elapsed_ms = round((time.perf_counter() - start_time) * 1000.0, 2)

    fake_count = sum(1 for r in row_results if r["predicted_class"] == "fake")
    genuine_count = sum(1 for r in row_results if r["predicted_class"] == "genuine")
    insufficient_count = sum(1 for r in row_results if r["status"] == "insufficient_evidence")
    invalid_count = sum(1 for r in row_results if r["status"] == "invalid_target")

    return {
        "batch_id": batch_id,
        "total_rows": len(row_results),
        "predicted_count": fake_count + genuine_count,
        "fake_count": fake_count,
        "genuine_count": genuine_count,
        "insufficient_evidence_count": insufficient_count,
        "invalid_target_count": invalid_count,
        "enrich_live": enrich_live,
        "detected_columns": col_map,
        "processing_time_ms": elapsed_ms,
        "results": row_results,
    }
