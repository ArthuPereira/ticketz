from unittest.mock import AsyncMock, MagicMock, patch
import pytest
from redis.exceptions import RedisError

from src.core.event_content import (
    from_dynamodb_friendly,
    obter_conteudo_evento,
    salvar_conteudo_evento,
    to_dynamodb_friendly,
)
from src.core.rate_limit import check_rate_limit
from src.core.trending import (
    WEIGHT_PURCHASE,
    WEIGHT_VIEW,
    obter_ids_em_alta,
    registrar_interacao_evento,
    remover_evento_trending,
)
from src.evento.schema import EventoConteudoUpsert


@pytest.mark.asyncio
async def test_rate_limit_permite_ate_limite_e_bloqueia_depois():
    mock_cache = AsyncMock()
    mock_cache.incr.side_effect = [1, 2, 3]
    mock_cache.ttl.return_value = 42

    with patch("src.core.rate_limit.get_cache_client", return_value=mock_cache):
        r1 = await check_rate_limit("auth_login", "ip:1.2.3.4", limit=2, window_seconds=60)
        assert r1.allowed is True
        assert r1.remaining == 1
        mock_cache.expire.assert_awaited_once_with("ratelimit:auth_login:ip:1.2.3.4", 60)

        r2 = await check_rate_limit("auth_login", "ip:1.2.3.4", limit=2, window_seconds=60)
        assert r2.allowed is True
        assert r2.remaining == 0

        r3 = await check_rate_limit("auth_login", "ip:1.2.3.4", limit=2, window_seconds=60)
        assert r3.allowed is False
        assert r3.remaining == 0
        assert r3.retry_after == 42


@pytest.mark.asyncio
async def test_rate_limit_fail_open_quando_valkey_indisponivel():
    mock_cache = AsyncMock()
    mock_cache.incr.side_effect = RedisError("Connection refused")

    with patch("src.core.rate_limit.get_cache_client", return_value=mock_cache):
        res = await check_rate_limit("purchase", "user:7", limit=15)
        assert res.allowed is True
        assert res.remaining == 15


@pytest.mark.asyncio
async def test_trending_registra_consulta_e_remove():
    mock_cache = AsyncMock()
    mock_cache.zrevrange.return_value = [("10", 12.0), ("3", 5.0)]

    with patch("src.core.trending.get_cache_client", return_value=mock_cache):
        await registrar_interacao_evento(10, WEIGHT_VIEW)
        await registrar_interacao_evento(10, WEIGHT_PURCHASE)
        await remover_evento_trending(99)
        top = await obter_ids_em_alta(limit=5)

    assert top == [(10, 12.0), (3, 5.0)]
    mock_cache.zincrby.assert_any_await("eventos:trending", WEIGHT_VIEW, "10")
    mock_cache.zincrby.assert_any_await("eventos:trending", WEIGHT_PURCHASE, "10")
    mock_cache.zrem.assert_awaited_once_with("eventos:trending", "99")


@pytest.mark.asyncio
async def test_event_content_schema_sanitizacao_e_dynamodb_roundtrip():
    payload = EventoConteudoUpsert(
        tags=["  Música ", "", "Ao Vivo"],
        programacao=[{"horario": "20:00", "titulo": "Show Principal"}],
        faq=[{"pergunta": "Tem meia?", "resposta": "Sim"}],
        regras=["  Documento com foto  ", ""],
        campos_extras={" Estacionamento ": " Gratuito ", " ": "ignorar"},
    )
    assert payload.tags == ["Música", "Ao Vivo"]
    assert payload.regras == ["Documento com foto"]
    assert payload.campos_extras == {"Estacionamento": "Gratuito"}

    mock_table = MagicMock()
    stored: dict = {}

    def _put_item(Item):
        stored[Item["evento_id"]] = Item

    def _get_item(Key):
        item = stored.get(Key["evento_id"])
        return {"Item": item} if item else {}

    mock_table.put_item.side_effect = _put_item
    mock_table.get_item.side_effect = _get_item

    mock_ddb = MagicMock()
    mock_ddb.Table.return_value = mock_table

    with patch("src.core.event_content.ensure_event_content_table_sync"), patch(
        "src.core.event_content.get_dynamodb_resource", return_value=mock_ddb
    ):
        vazio = await obter_conteudo_evento(42)
        assert vazio["evento_id"] == 42
        assert vazio["tags"] == []

        salvo = await salvar_conteudo_evento(42, payload.model_dump())
        assert salvo["evento_id"] == 42
        assert salvo["atualizado_em"] is not None

        carregado = await obter_conteudo_evento(42)
        assert carregado["tags"] == ["Música", "Ao Vivo"]
        assert carregado["campos_extras"] == {"Estacionamento": "Gratuito"}

    converted = from_dynamodb_friendly(to_dynamodb_friendly({"score": 4.5, "n": 2}))
    assert converted == {"score": 4.5, "n": 2}
