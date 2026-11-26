from dataclasses import dataclass
import logging
from typing import Annotated, Callable
from fastapi import Depends, HTTPException, Request, Response, status
from redis.exceptions import RedisError

from src.auth.dependencies import get_current_user
from src.core.cache import get_cache_client
from src.core.models import Usuario
from src.core.settings import settings

logger = logging.getLogger("ticketz.rate_limit")


@dataclass(frozen=True)
class RateLimitResult:
    allowed: bool
    limit: int
    remaining: int
    retry_after: int


def get_client_ip(request: Request) -> str:
    """Extrai o IP do cliente considerando X-Forwarded-For quando presente."""
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        first_ip = forwarded.split(",")[0].strip()
        if first_ip:
            return first_ip
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


async def check_rate_limit(
    scope: str,
    identifier: str,
    limit: int,
    window_seconds: int = 60,
) -> RateLimitResult:
    """Aplica janela fixa de rate limiting no Valkey com modo fail-open."""
    if not settings.RATE_LIMIT_ENABLED or limit <= 0:
        return RateLimitResult(allowed=True, limit=limit, remaining=limit, retry_after=0)

    cache = get_cache_client()
    key = f"ratelimit:{scope}:{identifier}"

    try:
        count = int(await cache.incr(key))
        if count == 1:
            await cache.expire(key, window_seconds)
            ttl = window_seconds
        else:
            ttl = int(await cache.ttl(key))
            if ttl < 0:
                await cache.expire(key, window_seconds)
                ttl = window_seconds

        remaining = max(0, limit - count)
        if count > limit:
            return RateLimitResult(
                allowed=False,
                limit=limit,
                remaining=0,
                retry_after=max(1, ttl),
            )
        return RateLimitResult(
            allowed=True,
            limit=limit,
            remaining=remaining,
            retry_after=0,
        )
    except RedisError as e:
        logger.warning(
            "Valkey indisponível no rate limit (%s/%s): %s. Aplicando fail-open.",
            scope,
            identifier,
            e,
        )
        return RateLimitResult(allowed=True, limit=limit, remaining=limit, retry_after=0)


def _apply_or_raise(response: Response, result: RateLimitResult) -> None:
    response.headers["X-RateLimit-Limit"] = str(result.limit)
    response.headers["X-RateLimit-Remaining"] = str(result.remaining)
    if not result.allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail={
                "codigo": "RATE_LIMIT_EXCEDIDO",
                "mensagem": f"Muitas requisições em pouco tempo. Aguarde {result.retry_after}s e tente novamente.",
                "retry_after": result.retry_after,
            },
            headers={
                "Retry-After": str(result.retry_after),
                "X-RateLimit-Limit": str(result.limit),
                "X-RateLimit-Remaining": "0",
            },
        )


def rate_limit_by_ip(
    scope: str,
    limit_getter: Callable[[], int],
    window_seconds: int = 60,
):
    """Dependência FastAPI para aplicar rate limiting por IP."""
    async def _dependency(request: Request, response: Response) -> None:
        if not settings.RATE_LIMIT_ENABLED:
            return
        ip = get_client_ip(request)
        result = await check_rate_limit(
            scope=scope,
            identifier=f"ip:{ip}",
            limit=limit_getter(),
            window_seconds=window_seconds,
        )
        _apply_or_raise(response, result)

    return _dependency


def rate_limit_by_user(
    scope: str,
    limit_getter: Callable[[], int],
    window_seconds: int = 60,
):
    """Dependência FastAPI para aplicar rate limiting por usuário autenticado."""
    async def _dependency(
        response: Response,
        current_user: Annotated[Usuario, Depends(get_current_user)],
    ) -> None:
        if not settings.RATE_LIMIT_ENABLED:
            return
        result = await check_rate_limit(
            scope=scope,
            identifier=f"user:{current_user.id}",
            limit=limit_getter(),
            window_seconds=window_seconds,
        )
        _apply_or_raise(response, result)

    return _dependency
