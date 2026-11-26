import asyncio
from datetime import datetime, timezone
from decimal import Decimal
import json
import logging
from typing import Any
from botocore.exceptions import ClientError
from fastapi import HTTPException, status

from src.core.dynamodb import get_dynamodb_client, get_dynamodb_resource
from src.core.settings import settings

logger = logging.getLogger("ticketz.event_content")

_table_ensured = False


def ensure_event_content_table_sync() -> None:
    """Cria a tabela de conteúdo rico de eventos no DynamoDB caso ainda não exista."""
    global _table_ensured
    if _table_ensured:
        return

    client = get_dynamodb_client()
    table_name = settings.DYNAMODB_TABLE
    try:
        client.describe_table(TableName=table_name)
        _table_ensured = True
        return
    except ClientError as e:
        code = e.response.get("Error", {}).get("Code", "")
        if code != "ResourceNotFoundException":
            raise

    try:
        client.create_table(
            TableName=table_name,
            KeySchema=[
                {"AttributeName": "evento_id", "KeyType": "HASH"},
            ],
            AttributeDefinitions=[
                {"AttributeName": "evento_id", "AttributeType": "N"},
            ],
            BillingMode="PAY_PER_REQUEST",
        )
        waiter = client.get_waiter("table_exists")
        waiter.wait(TableName=table_name)
        _table_ensured = True
        logger.info("Tabela DynamoDB '%s' provisionada automaticamente.", table_name)
    except ClientError as e:
        if e.response.get("Error", {}).get("Code") == "ResourceInUseException":
            _table_ensured = True
        else:
            raise


async def ensure_event_content_table() -> None:
    """Versão assíncrona da inicialização da tabela de conteúdo de eventos no DynamoDB."""
    try:
        await asyncio.to_thread(ensure_event_content_table_sync)
    except Exception as e:
        logger.warning("Não foi possível garantir a tabela do DynamoDB na subida: %s", e)


def to_dynamodb_friendly(data: Any) -> Any:
    """Converte estruturas Python em formatos compatíveis com DynamoDB (floats para Decimal)."""
    if data is None:
        return None
    return json.loads(json.dumps(data, default=str), parse_float=Decimal)


def from_dynamodb_friendly(item: Any) -> Any:
    """Converte tipos do DynamoDB (como Decimal) para tipos nativos do Python/JSON."""
    if isinstance(item, list):
        return [from_dynamodb_friendly(v) for v in item]
    if isinstance(item, dict):
        return {k: from_dynamodb_friendly(v) for k, v in item.items()}
    if isinstance(item, Decimal):
        return int(item) if item % 1 == 0 else float(item)
    return item


def _conteudo_vazio(evento_id: int) -> dict[str, Any]:
    return {
        "evento_id": evento_id,
        "tags": [],
        "programacao": [],
        "faq": [],
        "regras": [],
        "campos_extras": {},
        "atualizado_em": None,
    }


async def obter_conteudo_evento(evento_id: int) -> dict[str, Any]:
    """Busca o documento flexível de conteúdo rico de um evento no DynamoDB.
    Retorna estrutura vazia padrão se ainda não houver conteúdo cadastrado."""
    def _get():
        ensure_event_content_table_sync()
        dynamodb = get_dynamodb_resource()
        table = dynamodb.Table(settings.DYNAMODB_TABLE)
        return table.get_item(Key={"evento_id": evento_id})

    try:
        response = await asyncio.to_thread(_get)
    except Exception as e:
        logger.warning("Falha ao consultar conteúdo do evento %s no DynamoDB: %s", evento_id, e)
        return _conteudo_vazio(evento_id)

    item = response.get("Item")
    if not item:
        return _conteudo_vazio(evento_id)

    parsed = from_dynamodb_friendly(item)
    return {
        "evento_id": evento_id,
        "tags": parsed.get("tags", []),
        "programacao": parsed.get("programacao", []),
        "faq": parsed.get("faq", []),
        "regras": parsed.get("regras", []),
        "campos_extras": parsed.get("campos_extras", {}),
        "atualizado_em": parsed.get("atualizado_em"),
    }


async def salvar_conteudo_evento(evento_id: int, conteudo: dict[str, Any]) -> dict[str, Any]:
    """Cria ou substitui o documento de conteúdo rico do evento no DynamoDB."""
    agora = datetime.now(timezone.utc).isoformat()
    documento = {
        "evento_id": evento_id,
        "tags": conteudo.get("tags", []),
        "programacao": conteudo.get("programacao", []),
        "faq": conteudo.get("faq", []),
        "regras": conteudo.get("regras", []),
        "campos_extras": conteudo.get("campos_extras", {}),
        "atualizado_em": agora,
    }

    item_ddb = to_dynamodb_friendly(documento)

    def _put():
        ensure_event_content_table_sync()
        dynamodb = get_dynamodb_resource()
        table = dynamodb.Table(settings.DYNAMODB_TABLE)
        try:
            table.put_item(Item=item_ddb)
        except ClientError as err:
            if err.response.get("Error", {}).get("Code") == "ResourceNotFoundException":
                global _table_ensured
                _table_ensured = False
                ensure_event_content_table_sync()
                table.put_item(Item=item_ddb)
            else:
                raise

    try:
        await asyncio.to_thread(_put)
    except Exception as e:
        logger.error("Erro ao salvar conteúdo do evento %s no DynamoDB: %s", evento_id, e)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Serviço de conteúdo do evento temporariamente indisponível",
        )

    return documento


async def check_dynamodb_ready() -> bool:
    """Verifica se a tabela do DynamoDB está acessível e ativa."""
    def _describe():
        ensure_event_content_table_sync()
        client = get_dynamodb_client()
        res = client.describe_table(TableName=settings.DYNAMODB_TABLE)
        return res.get("Table", {}).get("TableStatus") in ("ACTIVE", "UPDATING")

    try:
        return await asyncio.to_thread(_describe)
    except Exception as e:
        logger.warning("DynamoDB health check falhou: %s", e)
        return False
