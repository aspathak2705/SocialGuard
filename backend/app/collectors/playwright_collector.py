import asyncio
import logging
import re
import time
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple
from urllib.parse import parse_qs, unquote, urlparse

from app.collectors.base import BaseCollector
from app.schemas.account import AccountTarget, ALLOWED_HOSTS
from app.schemas.collection import (
    CollectorSource,
    CollectorCapability,
    DataSourceStatus,
    DataSourceExecutionStatus,
    AccountObservation,
)

logger = logging.getLogger("socialguard.collectors.playwright")


class PlaywrightCollector(BaseCollector):
    """
    Browser-based collector adapter using Playwright.
    Enforces URL destination checks, no stealth/bypass hacks, bounded execution, and reliable resource cleanup.
    """

    @property
    def source(self) -> CollectorSource:
        return CollectorSource.PLAYWRIGHT

    @property
    def capabilities(self) -> List[CollectorCapability]:
        return [CollectorCapability.BROWSER_RENDER]

    @staticmethod
    def _parse_abbreviated_count(raw_num: str) -> Optional[int]:
        """Parses Instagram public meta counts like '5,045', '104M', '1.5K', '2.3B'."""
        cleaned = raw_num.strip().replace(",", "").upper()
        if not cleaned:
            return None
        multiplier = 1
        if cleaned.endswith("K"):
            multiplier = 1_000
            cleaned = cleaned[:-1]
        elif cleaned.endswith("M"):
            multiplier = 1_000_000
            cleaned = cleaned[:-1]
        elif cleaned.endswith("B"):
            multiplier = 1_000_000_000
            cleaned = cleaned[:-1]
        try:
            return int(float(cleaned) * multiplier)
        except ValueError:
            return None

    @classmethod
    def _parse_public_meta(cls, username: str, page_title: str, meta_tags: Dict[str, str]) -> Dict[str, object]:
        """Extracts strictly public profile signals from Instagram OpenGraph/description meta tags."""
        extracted: Dict[str, object] = {}

        og_title = meta_tags.get("og:title") or page_title or ""
        # Example: "NASA (@nasa) • Instagram photos and videos"
        title_match = re.match(r"^(.*?)\s*\(@([a-zA-Z0-9._]+)\)", og_title)
        if title_match:
            full_name = title_match.group(1).strip()
            if full_name:
                extracted["full_name"] = full_name

        og_image = meta_tags.get("og:image")
        if og_image:
            extracted["has_profile_pic"] = True

        desc_text = meta_tags.get("description") or meta_tags.get("og:description") or ""
        counts_match = re.search(
            r"([\d.,]+[KMBkmb]?)\s+Followers,\s+([\d.,]+[KMBkmb]?)\s+Following,\s+([\d.,]+[KMBkmb]?)\s+Posts",
            desc_text,
        )
        if counts_match:
            followers = cls._parse_abbreviated_count(counts_match.group(1))
            following = cls._parse_abbreviated_count(counts_match.group(2))
            posts = cls._parse_abbreviated_count(counts_match.group(3))
            if followers is not None:
                extracted["followers_count"] = followers
            if following is not None:
                extracted["following_count"] = following
            if posts is not None:
                extracted["posts_count"] = posts

        bio_match = re.search(r'on Instagram:\s*"(.*)"\s*$', desc_text, re.DOTALL)
        if bio_match:
            extracted["biography"] = bio_match.group(1).strip()

        return extracted

    def is_available(self) -> Tuple[bool, Optional[str]]:
        try:
            import playwright  # noqa
            # Note: browser binaries might still need playwright install chromium
            return True, None
        except ImportError:
            return False, "playwright library is not installed."

    async def collect(
        self,
        target: AccountTarget,
        timeout_seconds: float = 12.0,
    ) -> Tuple[DataSourceStatus, Optional[AccountObservation]]:
        available, reason = self.is_available()
        if not available:
            return (
                DataSourceStatus(
                    source=self.source,
                    status=DataSourceExecutionStatus.UNAVAILABLE,
                    error_code="DEPENDENCY_MISSING",
                    error_message=reason,
                    collection_timestamp=datetime.now(timezone.utc),
                ),
                None,
            )

        start_time = time.perf_counter()
        capabilities_attempted = self.capabilities

        try:
            from playwright.async_api import async_playwright

            async with async_playwright() as p:
                browser = None
                context = None
                try:
                    browser = await p.chromium.launch(headless=True)
                except Exception:
                    elapsed = (time.perf_counter() - start_time) * 1000
                    return (
                        DataSourceStatus(
                            source=self.source,
                            status=DataSourceExecutionStatus.UNAVAILABLE,
                            duration_ms=round(elapsed, 2),
                            capabilities_attempted=capabilities_attempted,
                            error_code="BROWSER_BINARY_MISSING",
                            error_message="Playwright browser binary (chromium) not installed. Run 'playwright install chromium' to enable.",
                            retryable=False,
                            collection_timestamp=datetime.now(timezone.utc),
                        ),
                        None,
                    )

                try:
                    context = await browser.new_context(
                        viewport={"width": 1280, "height": 800},
                        user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                    )
                    page = await context.new_page()

                    # Safety: ensure destination is exact canonical URL
                    response = await page.goto(
                        target.canonical_profile_url,
                        timeout=int(timeout_seconds * 1000),
                        wait_until="domcontentloaded",
                    )

                    # Validate final redirected URL hostname strictly against ALLOWED_HOSTS
                    final_url = page.url
                    parsed_final = urlparse(final_url)
                    final_host = (parsed_final.hostname or "").lower()
                    if parsed_final.scheme.lower() not in ("http", "https") or final_host not in ALLOWED_HOSTS:
                        elapsed = (time.perf_counter() - start_time) * 1000
                        return (
                            DataSourceStatus(
                                source=self.source,
                                status=DataSourceExecutionStatus.FAILED,
                                duration_ms=round(elapsed, 2),
                                capabilities_attempted=capabilities_attempted,
                                error_code="UNEXPECTED_REDIRECT",
                                error_message=f"Browser redirected to unexpected destination host: {final_host or 'unknown'}",
                                retryable=False,
                                collection_timestamp=datetime.now(timezone.utc),
                            ),
                            None,
                        )

                    try:
                        await page.wait_for_selector("header", timeout=2500)
                    except Exception:
                        pass

                    page_title = await page.title()
                    status_code = response.status if response else 200
                    dom_data = await page.evaluate(
                        """() => {
                            const out = {};
                            for (const m of document.querySelectorAll('meta')) {
                                const key = m.getAttribute('property') || m.getAttribute('name');
                                const val = m.getAttribute('content');
                                if (key && val && !(key in out)) out[key] = val;
                            }
                            const header = document.querySelector('header');
                            const bodyText = (document.body ? document.body.innerText : '').toLowerCase();
                            const isPrivateText = bodyText.includes('this account is private');
                            const headerLinks = header ? Array.from(header.querySelectorAll('a[href]')).map(a => a.getAttribute('href')) : [];
                            return {
                                meta: out,
                                hasHeader: Boolean(header),
                                isPrivateText: isPrivateText,
                                headerLinks: headerLinks
                            };
                        }"""
                    )
                    meta_tags = dom_data.get("meta", {}) if isinstance(dom_data, dict) else {}
                    elapsed = (time.perf_counter() - start_time) * 1000
                finally:
                    if context is not None:
                        try:
                            await context.close()
                        except Exception:
                            pass
                    if browser is not None:
                        try:
                            await browser.close()
                        except Exception:
                            pass

                # Check if login wall was encountered
                if "login" in page_title.lower() or status_code in (401, 403):
                    return (
                        DataSourceStatus(
                            source=self.source,
                            status=DataSourceExecutionStatus.PARTIAL,
                            duration_ms=round(elapsed, 2),
                            capabilities_attempted=capabilities_attempted,
                            collected_field_names=["page_title", "status_code"],
                            error_code="LOGIN_WALL_ENCOUNTERED",
                            error_message="Instagram presented a login barrier for unauthenticated browser session.",
                            retryable=False,
                            collection_timestamp=datetime.now(timezone.utc),
                        ),
                        AccountObservation(
                            username=target.normalized_username,
                            raw_metadata_sample={"title": page_title, "status": status_code},
                            source_provenance=self.source,
                            completeness_score=0.2,
                        ),
                    )

                parsed_profile = self._parse_public_meta(
                    target.normalized_username,
                    page_title,
                    meta_tags if isinstance(meta_tags, dict) else {},
                )
                if isinstance(dom_data, dict):
                    if dom_data.get("isPrivateText"):
                        parsed_profile["is_private"] = True
                    elif dom_data.get("hasHeader"):
                        parsed_profile["is_private"] = False

                    for href in dom_data.get("headerLinks") or []:
                        if not isinstance(href, str) or not href.startswith("http"):
                            continue
                        if "l.instagram.com" in href:
                            qs = parse_qs(urlparse(href).query)
                            if "u" in qs and qs["u"]:
                                parsed_profile["external_url"] = unquote(qs["u"][0])
                                break
                        host = (urlparse(href).hostname or "").lower()
                        if host and not any(d in host for d in ("instagram.com", "threads.com", "threads.net", "facebook.com", "meta.com")):
                            parsed_profile["external_url"] = href
                            break

                collected_fields = ["page_title", "dom_content"] + list(parsed_profile.keys())
                all_expected = [
                    "full_name", "biography", "posts_count", "followers_count",
                    "following_count", "has_profile_pic", "is_private", "external_url"
                ]
                missing_fields = [k for k in all_expected if k not in parsed_profile]
                observed_core_count = sum(1 for k in all_expected if k in parsed_profile)

                return (
                    DataSourceStatus(
                        source=self.source,
                        status=DataSourceExecutionStatus.SUCCESS,
                        duration_ms=round(elapsed, 2),
                        capabilities_attempted=capabilities_attempted,
                        collected_field_names=collected_fields,
                        missing_field_names=missing_fields,
                        collection_timestamp=datetime.now(timezone.utc),
                    ),
                    AccountObservation(
                        username=target.normalized_username,
                        full_name=parsed_profile.get("full_name"),
                        biography=parsed_profile.get("biography"),
                        is_private=parsed_profile.get("is_private"),
                        posts_count=parsed_profile.get("posts_count"),
                        followers_count=parsed_profile.get("followers_count"),
                        following_count=parsed_profile.get("following_count"),
                        has_profile_pic=parsed_profile.get("has_profile_pic"),
                        external_url=parsed_profile.get("external_url"),
                        raw_metadata_sample={"title": page_title},
                        source_provenance=self.source,
                        completeness_score=round(observed_core_count / len(all_expected), 2),
                    ),
                )

        except asyncio.TimeoutError:
            elapsed = (time.perf_counter() - start_time) * 1000
            return (
                DataSourceStatus(
                    source=self.source,
                    status=DataSourceExecutionStatus.TIMED_OUT,
                    duration_ms=round(elapsed, 2),
                    capabilities_attempted=capabilities_attempted,
                    error_code="TIMEOUT",
                    error_message=f"Playwright navigation timed out after {timeout_seconds}s.",
                    retryable=True,
                    collection_timestamp=datetime.now(timezone.utc),
                ),
                None,
            )
        except Exception as e:
            elapsed = (time.perf_counter() - start_time) * 1000
            if "Timeout" in type(e).__name__:
                return (
                    DataSourceStatus(
                        source=self.source,
                        status=DataSourceExecutionStatus.TIMED_OUT,
                        duration_ms=round(elapsed, 2),
                        capabilities_attempted=capabilities_attempted,
                        error_code="TIMEOUT",
                        error_message=f"Playwright navigation timed out after {timeout_seconds}s.",
                        retryable=True,
                        collection_timestamp=datetime.now(timezone.utc),
                    ),
                    None,
                )
            logger.warning(f"Playwright execution error for @{target.normalized_username}: {e}")
            return (
                DataSourceStatus(
                    source=self.source,
                    status=DataSourceExecutionStatus.FAILED,
                    duration_ms=round(elapsed, 2),
                    capabilities_attempted=capabilities_attempted,
                    error_code="BROWSER_ERROR",
                    error_message="Playwright browser session failed during inspection.",
                    retryable=False,
                    collection_timestamp=datetime.now(timezone.utc),
                ),
                None,
            )
