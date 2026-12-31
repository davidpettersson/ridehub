import logging
import time
from dataclasses import dataclass
from ipaddress import IPv6Address, ip_address, ip_network

from django.core.cache import caches
from django.utils.crypto import salted_hmac

logger = logging.getLogger(__name__)

RATE_LIMIT_CACHE = 'rate_limits'
IPV6_CLIENT_PREFIX = 64

MINUTE = 60
HOUR = 60 * MINUTE


@dataclass(frozen=True)
class RateLimit:
    name: str
    limit: int
    window_seconds: int


LOGIN_LINK_PER_ADDRESS = RateLimit('login_link_per_address', limit=50, window_seconds=15 * MINUTE)
LOGIN_LINK_PER_EMAIL = RateLimit('login_link_per_email', limit=5, window_seconds=15 * MINUTE)
REGISTRATION_PER_ADDRESS = RateLimit('registration_per_address', limit=100, window_seconds=HOUR)
REGISTRATION_PER_EMAIL = RateLimit('registration_per_email', limit=10, window_seconds=HOUR)
ADMIN_LOGIN_PER_ADDRESS = RateLimit('admin_login_per_address', limit=10, window_seconds=15 * MINUTE)
ADMIN_LOGIN_PER_ACCOUNT = RateLimit('admin_login_per_account', limit=50, window_seconds=HOUR)


class RateLimitService:
    def seconds_until_allowed(self, rate_limit: RateLimit, identifier: str | None) -> int:
        if not identifier:
            return 0

        now = int(time.time())
        window, elapsed = divmod(now, rate_limit.window_seconds)

        try:
            attempts = self._count_attempt(rate_limit, identifier, window)
        except Exception:
            logger.exception('Rate limit %s could not be checked; allowing the request', rate_limit.name)
            return 0

        if attempts <= rate_limit.limit:
            return 0

        logger.warning('Rate limit %s exceeded', rate_limit.name)
        return rate_limit.window_seconds - elapsed

    def group_address(self, address: str | None) -> str | None:
        if not address:
            return None

        try:
            parsed = ip_address(address)
        except ValueError:
            return address

        if isinstance(parsed, IPv6Address):
            if parsed.ipv4_mapped:
                return str(parsed.ipv4_mapped)
            return str(ip_network((parsed.packed, IPV6_CLIENT_PREFIX), strict=False))

        return str(parsed)

    def _count_attempt(self, rate_limit: RateLimit, identifier: str, window: int) -> int:
        cache = caches[RATE_LIMIT_CACHE]
        key = f'{rate_limit.name}:{window}:{self._digest(rate_limit, identifier)}'
        cache.add(key, 0, timeout=rate_limit.window_seconds)

        try:
            return cache.incr(key)
        except ValueError:
            return 1

    def _digest(self, rate_limit: RateLimit, identifier: str) -> str:
        return salted_hmac(rate_limit.name, identifier, algorithm='sha256').hexdigest()
