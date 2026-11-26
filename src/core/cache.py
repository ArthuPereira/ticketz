import asyncio
import json
import logging
from typing import Any, Awaitable, Callable, Optional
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
) -> Any:
    """Padrão cache-aside resiliente.
    Se o Valkey estiver fora do ar ou falhar, vai direto ao banco sem lançar 500."""
    cache = get_cache_client()
    try:
        bruto = await cache.get(chave)
        if bruto is not None:
            return json.loads(bruto)
    except RedisError as e:
        logger.warning("Valkey indisponível na leitura de '%s': %s. Indo ao banco de dados.", chave, e)

    valor = await carregar()

    if valor is not None:
        try:
            await cache.set(chave, json.dumps(valor), ex=ttl)
        except RedisError as e:
            logger.warning("Valkey indisponível na escrita de '%s': %s.", chave, e)

    return valor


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


async def check_cache_ready() -> bool:
    """Checa se o Valkey responde ao ping dentro do timeout."""
    cache = get_cache_client()
    try:
        return bool(await cache.ping())
    except Exception:
        return False
