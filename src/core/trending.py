import logging
from redis.exceptions import RedisError

from src.core.cache import get_cache_client

logger = logging.getLogger("ticketz.trending")

TRENDING_KEY = "eventos:trending"
WEIGHT_VIEW = 1.0
WEIGHT_PURCHASE = 5.0


async def registrar_interacao_evento(evento_id: int, peso: float = WEIGHT_VIEW) -> None:
    """Incrementa a pontuação de popularidade de um evento no Sorted Set do Valkey.
    Opera em modo fail-open caso o Valkey esteja indisponível."""
    cache = get_cache_client()
    try:
        await cache.zincrby(TRENDING_KEY, peso, str(evento_id))
    except RedisError as e:
        logger.warning("Valkey indisponível ao pontuar evento %s no ranking: %s", evento_id, e)


async def remover_evento_trending(evento_id: int) -> None:
    """Remove um evento (ex: desativado/soft delete) do ranking em alta no Valkey."""
    cache = get_cache_client()
    try:
        await cache.zrem(TRENDING_KEY, str(evento_id))
    except RedisError as e:
        logger.warning("Valkey indisponível ao remover evento %s do ranking: %s", evento_id, e)


async def obter_ids_em_alta(limit: int = 15) -> list[tuple[int, float]]:
    """Retorna lista ordenada de tuplas (evento_id, score) dos eventos mais populares."""
    cache = get_cache_client()
    try:
        bruto = await cache.zrevrange(TRENDING_KEY, 0, max(limit - 1, 0), withscores=True)
        resultado: list[tuple[int, float]] = []
        for membro, score in bruto:
            try:
                resultado.append((int(membro), float(score)))
            except (TypeError, ValueError):
                continue
        return resultado
    except RedisError as e:
        logger.warning("Valkey indisponível ao consultar ranking em alta: %s", e)
        return []
