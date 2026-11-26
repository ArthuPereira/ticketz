import asyncio
from functools import lru_cache
from io import BytesIO
import logging
from typing import Any, Optional
import uuid
import boto3
from botocore.client import Config
from fastapi import HTTPException, UploadFile, status
from PIL import Image

from src.core.settings import settings

logger = logging.getLogger("ticketz.storage")

MAX_FILE_SIZE = 5 * 1024 * 1024  # 5 MB
MAX_DIMENSION = 8000
MAX_PIXELS = 40_000_000

FORMAT_EXT_MAP = {
    "JPEG": "jpg",
    "PNG": "png",
    "WEBP": "webp",
}

CONTENT_TYPE_MAP = {
    "JPEG": "image/jpeg",
    "PNG": "image/png",
    "WEBP": "image/webp",
}


def _get_storage_kwargs(endpoint_url: str | None) -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "region_name": settings.STORAGE_REGION,
        "config": Config(
            s3={"addressing_style": "path"},
            signature_version="s3v4",
        ),
    }
    if endpoint_url:
        kwargs["endpoint_url"] = endpoint_url
    if settings.STORAGE_ACCESS_KEY_ID:
        kwargs["aws_access_key_id"] = settings.STORAGE_ACCESS_KEY_ID
    if settings.STORAGE_SECRET_ACCESS_KEY:
        kwargs["aws_secret_access_key"] = settings.STORAGE_SECRET_ACCESS_KEY
    return kwargs


@lru_cache
def get_storage_client():
    """Retorna cliente de object storage para operações internas (upload, delete, head) no Garage."""
    return boto3.client("s3", **_get_storage_kwargs(settings.STORAGE_ENDPOINT_URL))


@lru_cache
def get_storage_public_client():
    """Retorna cliente de object storage configurado com o endpoint público para assinar presigned URLs no Garage."""
    endpoint = settings.STORAGE_PUBLIC_ENDPOINT_URL or settings.STORAGE_ENDPOINT_URL
    return boto3.client("s3", **_get_storage_kwargs(endpoint))


def gerar_presigned_url(key: Optional[str], expires_in: int = 3600) -> Optional[str]:
    """Gera uma presigned URL temporária para leitura do objeto no Garage."""
    if not key:
        return None
    try:
        storage_client = get_storage_public_client()
        return storage_client.generate_presigned_url(
            "get_object",
            Params={"Bucket": settings.storage_bucket_banners, "Key": key},
            ExpiresIn=expires_in,
        )
    except Exception as e:
        logger.error("Erro ao gerar presigned URL para chave %s: %s", key, e)
        return None


async def upload_banner(evento_id: int, arquivo: UploadFile) -> str:
    """Valida o arquivo de banner (tamanho, formato real, dimensões) e realiza o upload para o Garage."""
    # 1. Ler até MAX+1 bytes para conferir tamanho
    conteudo = await arquivo.read(MAX_FILE_SIZE + 1)
    if len(conteudo) > MAX_FILE_SIZE:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail="Arquivo muito grande. O limite máximo permitido é de 5MB.",
        )

    # 2. Validar integridade e formato com Pillow
    try:
        img = Image.open(BytesIO(conteudo))
        formato = (img.format or "").upper()
        if formato not in FORMAT_EXT_MAP:
            raise HTTPException(
                status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                detail=f"Formato de imagem não suportado: {formato}. Formatos aceitos: JPEG, PNG e WebP.",
            )
        img.verify()
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="Arquivo inválido ou não é uma imagem reconhecida.",
        )

    # 3. Reabrir para checar dimensões (img.verify() invalida o objeto)
    try:
        img_check = Image.open(BytesIO(conteudo))
        largura, altura = img_check.size
        if largura > MAX_DIMENSION or altura > MAX_DIMENSION or (largura * altura > MAX_PIXELS):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Dimensões da imagem excedem os limites suportados.",
            )
    except HTTPException:
        raise
    except Exception as e:
        logger.warning("Falha na validação de dimensões da imagem: %s", e)

    # 4. Gerar chave única no object storage
    extensao = FORMAT_EXT_MAP[formato]
    chave = f"eventos/{evento_id}/banner-{uuid.uuid4().hex[:8]}.{extensao}"
    content_type = CONTENT_TYPE_MAP[formato]

    # 5. Upload via threadpool
    def _upload():
        storage_client = get_storage_client()
        storage_client.put_object(
            Bucket=settings.storage_bucket_banners,
            Key=chave,
            Body=conteudo,
            ContentType=content_type,
        )

    await asyncio.to_thread(_upload)
    return chave


def put_ticket_pdf(key: str, content: bytes) -> None:
    """Envia o arquivo PDF do ingresso para o Garage de forma síncrona (destinado ao uso com asyncio.to_thread)."""
    storage_client = get_storage_client()
    storage_client.put_object(
        Bucket=settings.storage_bucket_tickets,
        Key=key,
        Body=content,
        ContentType="application/pdf",
    )


def gerar_presigned_download_url(
    key: Optional[str],
    ingresso_id: int,
    expires_in: int = 300,
) -> Optional[str]:
    """Gera presigned URL de download com Content-Disposition attachment e expiração padrão de 5 minutos."""
    if not key:
        return None
    try:
        storage_client = get_storage_public_client()
        return storage_client.generate_presigned_url(
            "get_object",
            Params={
                "Bucket": settings.storage_bucket_tickets,
                "Key": key,
                "ResponseContentType": "application/pdf",
                "ResponseContentDisposition": f'attachment; filename="ingresso-{ingresso_id}.pdf"',
            },
            ExpiresIn=expires_in,
        )
    except Exception as e:
        logger.error("Erro ao gerar presigned URL de download para ingresso %s: %s", ingresso_id, e)
        return None


async def delete_object(key: Optional[str]) -> None:
    """Remove um objeto do bucket de banners no Garage sem interromper a requisição em caso de falha."""
    if not key:
        return

    def _delete():
        storage_client = get_storage_client()
        storage_client.delete_object(Bucket=settings.storage_bucket_banners, Key=key)

    try:
        await asyncio.to_thread(_delete)
    except Exception as e:
        logger.warning("Falha ao remover objeto %s do storage: %s", key, e)
