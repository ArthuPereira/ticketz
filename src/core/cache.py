import asyncio
import json
import logging
from typing import Any, Awaitable, Callable, Optional, Tuple
import redis.asyncio as aioredis
from redis.exceptions import RedisError

from src.core.settings import settings

logger = logging.getLogger("ticketz.cache")

_cache_client: Optional[aioredis.Redis] = None
_client_loop: Optional[asyncio.AbstractEventLoop] = None


def get_cache_client() -> aioredis.Redis:
    """Retorna cliente único do Valkey configurado com timeouts agressivos (0.5s).
    Re-instancia o cliente se o event loop for alterado (comum em suítes de testes)."""
    global _cache_client, _client_loop
    try:
        current_loop = asyncio.get_running_loop()
    except RuntimeError:
        current_loop = None

    if _cache_client is None or (_client_loop is not None and _client_loop != current_loop):
        _cache_client = aioredis.from_url(
            settings.cache_url,
            socket_timeout=0.5,
            socket_connect_timeout=0.5,
            decode_responses=True,
        )
        _client_loop = current_loop
    return _cache_client


async def close_cache_client() -> None:
    """Fecha a conexão do cliente Valkey."""
    global _cache_client
    if _cache_client is not None:
        try:
            await _cache_client.aclose()
        except Exception as e:
            logger.warning("Erro ao fechar cliente Valkey: %s", e)
        finally:
            _cache_client = None


async def get_or_set(
    chave: str,
    ttl: int,
    carregar: Callable[[], Awaitable[Any]],
) -> Tuple[Any, bool]:
    """Padrão cache-aside resiliente.
    Retorna uma tupla (valor, hit: bool).
    Se o Valkey estiver fora do ar ou falhar, vai direto ao banco (miss) sem lançar 500."""
    cache = get_cache_client()
    try:
        bruto = await cache.get(chave)
        if bruto is not None:
            try:
                await cache.incr("cache:hits")
            except RedisError:
                pass
            return json.loads(bruto), True
    except RedisError as e:
        logger.warning("Valkey indisponível na leitura de '%s': %s. Indo ao banco de dados.", chave, e)

    # Cache miss ou cache com erro: carrega do banco
    valor = await carregar()

    # Se o valor existe, grava no cache (não cacheia 404 / None)
    if valor is not None:
        try:
            await cache.set(chave, json.dumps(valor), ex=ttl)
            await cache.incr("cache:misses")
        except RedisError as e:
            logger.warning("Valkey indisponível na escrita de '%s': %s.", chave, e)

    return valor, False


async def get_lista_versao() -> int:
    """Obtém a versão atual da lista de eventos para chaveamento de páginas."""
    cache = get_cache_client()
    try:
        v = await cache.get("eventos:lista:versao")
        if v is None:
            await cache.set("eventos:lista:versao", 1)
            return 1
        return int(v)
    except RedisError:
        return 1


async def incrementar_versao_lista() -> int:
    """Incrementa a versão da lista para invalidar todas as páginas sem necessidade de SCAN."""
    cache = get_cache_client()
    try:
        return await cache.incr("eventos:lista:versao")
    except RedisError as e:
        logger.warning("Falha ao incrementar versão da lista no Valkey: %s", e)
        return 1


async def invalidar_evento(evento_id: int) -> None:
    """Invalida a chave de cache de um evento específico."""
    cache = get_cache_client()
    try:
        await cache.delete(f"evento:{evento_id}")
    except RedisError as e:
        logger.warning("Falha ao invalidar evento:%s no Valkey: %s", evento_id, e)


async def invalidar_escrita_evento(evento_id: int) -> None:
    """Invalidação completa para alterações em eventos (PUT, DELETE, POST, Banner):
    apaga a chave individual e incrementa a versão da lista."""
    await invalidar_evento(evento_id)
    await incrementar_versao_lista()


async def get_cache_stats() -> dict[str, int]:
    """Retorna os contadores de hits e misses do cache."""
    cache = get_cache_client()
    try:
        hits = await cache.get("cache:hits")
        misses = await cache.get("cache:misses")
        return {
            "hits": int(hits) if hits else 0,
            "misses": int(misses) if misses else 0,
        }
    except RedisError:
        return {"hits": 0, "misses": 0}


async def check_cache_ready() -> bool:
    """Checa se o Valkey responde ao ping dentro do timeout."""
    cache = get_cache_client()
    try:
        return bool(await cache.ping())
    except Exception:
        return False
