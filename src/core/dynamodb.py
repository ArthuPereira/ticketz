from functools import lru_cache
from typing import Any
import boto3

from src.core.settings import settings


def _get_dynamodb_kwargs() -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "region_name": settings.AWS_REGION,
        "aws_access_key_id": settings.AWS_ACCESS_KEY_ID or "local",
        "aws_secret_access_key": settings.AWS_SECRET_ACCESS_KEY or "local",
    }
    endpoint = settings.DYNAMODB_ENDPOINT_URL or settings.AWS_ENDPOINT_URL
    if endpoint:
        kwargs["endpoint_url"] = endpoint
    if settings.AWS_SESSION_TOKEN:
        kwargs["aws_session_token"] = settings.AWS_SESSION_TOKEN
    return kwargs


@lru_cache
def get_dynamodb_client():
    """Retorna cliente baixo nível do DynamoDB (único serviço AWS em uso)."""
    return boto3.client("dynamodb", **_get_dynamodb_kwargs())


@lru_cache
def get_dynamodb_resource():
    """Retorna resource de alto nível do DynamoDB (único serviço AWS em uso)."""
    return boto3.resource("dynamodb", **_get_dynamodb_kwargs())
