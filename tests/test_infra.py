from datetime import datetime, timedelta, timezone
from io import BytesIO
from unittest.mock import patch
from botocore.exceptions import ClientError
from fastapi import status
import httpx
from httpx import ASGITransport, AsyncClient
from PIL import Image
import pytest
from redis.exceptions import RedisError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from src.core.cache import get_cache_client
from src.core.database import get_db
from src.core.dynamodb import get_dynamodb_resource
from src.core.event_content import ensure_event_content_table_sync
from src.core.settings import settings
from src.core.storage import get_storage_client
from src.main import app

test_engine = create_async_engine(settings.database_url, poolclass=NullPool)
TestSessionLocal = async_sessionmaker(
    bind=test_engine, class_=AsyncSession, expire_on_commit=False
)


async def override_get_db():
    async with TestSessionLocal() as session:
        yield session


app.dependency_overrides[get_db] = override_get_db


def _limpar_dynamodb():
    try:
        ensure_event_content_table_sync()
        dynamodb = get_dynamodb_resource()
        table = dynamodb.Table(settings.DYNAMODB_TABLE)
        scan = table.scan(ProjectionExpression="evento_id")
        with table.batch_writer() as batch:
            for item in scan.get("Items", []):
                batch.delete_item(Key={"evento_id": item["evento_id"]})
    except Exception:
        pass


@pytest.fixture(autouse=True)
async def clean_database_and_cache():
    """Garante tabelas do Postgres, Valkey e DynamoDB limpos para cada teste."""
    async with TestSessionLocal() as session:
        await session.execute(
            text(
                "TRUNCATE TABLE ingressos, eventos, usuarios RESTART IDENTITY CASCADE;"
            )
        )
        await session.commit()

    cache = get_cache_client()
    try:
        await cache.flushdb()
    except Exception:
        pass

    _limpar_dynamodb()

    yield

    async with TestSessionLocal() as session:
        await session.execute(
            text(
                "TRUNCATE TABLE ingressos, eventos, usuarios RESTART IDENTITY CASCADE;"
            )
        )
        await session.commit()

    try:
        await cache.flushdb()
    except Exception:
        pass

    _limpar_dynamodb()


def gerar_imagem_bytes(formato: str = "PNG", tamanho: tuple[int, int] = (100, 100)) -> bytes:
    """Gera bytes de uma imagem válida em memória."""
    img = Image.new("RGB", tamanho, color="blue")
    buf = BytesIO()
    img.save(buf, format=formato)
    return buf.getvalue()


async def criar_usuario_e_token(
    client: AsyncClient,
    email: str,
    papel: str = "organizer",
    nome: str = "Org Infra",
) -> tuple[int, str]:
    res = await client.post(
        "/auth/register",
        json={"nome": nome, "email": email, "senha": "senhaforte123", "papel": papel},
    )
    user_id = res.json()["id"]
    res_login = await client.post(
        "/auth/login",
        json={"email": email, "senha": "senhaforte123"},
    )
    token = res_login.json()["access_token"]
    return user_id, token


async def criar_evento_helper(
    client: AsyncClient,
    token: str,
    nome: str = "Evento Infra",
    total_ingressos: int = 10,
) -> dict:
    data_futura = (datetime.now(timezone.utc) + timedelta(days=5)).isoformat()
    res = await client.post(
        "/eventos",
        json={
            "nome": nome,
            "descricao": "Show de tecnologia",
            "local": "Auditório Central",
            "data": data_futura,
            "total_ingressos": total_ingressos,
        },
        headers={"Authorization": f"Bearer {token}"},
    )
    return res.json()


# =========================================================================
# 5A: Object Storage (Garage) e Banner
# =========================================================================


@pytest.mark.asyncio
async def test_banner_por_quem_nao_e_dono_retorna_403():
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        _, token_dono = await criar_usuario_e_token(client, "dono@teste.com")
        _, token_outro = await criar_usuario_e_token(client, "outro@teste.com")

        evento = await criar_evento_helper(client, token_dono)
        img_bytes = gerar_imagem_bytes("PNG")

        res = await client.post(
            f"/eventos/{evento['id']}/banner",
            files={"arquivo": ("banner.png", img_bytes, "image/png")},
            headers={"Authorization": f"Bearer {token_outro}"},
        )
        assert res.status_code == status.HTTP_403_FORBIDDEN


@pytest.mark.asyncio
async def test_banner_arquivo_maior_que_5mb_retorna_413():
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        _, token = await criar_usuario_e_token(client, "org5mb@teste.com")
        evento = await criar_evento_helper(client, token)

        payload_grande = b"0" * (5 * 1024 * 1024 + 10)
        res = await client.post(
            f"/eventos/{evento['id']}/banner",
            files={"arquivo": ("enorme.png", payload_grande, "image/png")},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert res.status_code == status.HTTP_413_CONTENT_TOO_LARGE


@pytest.mark.asyncio
async def test_banner_arquivo_falso_ou_invalido_retorna_415():
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        _, token = await criar_usuario_e_token(client, "orgfalso@teste.com")
        evento = await criar_evento_helper(client, token)

        payload_txt = b"<html><body>Not an image</body></html>"
        res = await client.post(
            f"/eventos/{evento['id']}/banner",
            files={"arquivo": ("fraude.png", payload_txt, "image/png")},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert res.status_code == status.HTTP_415_UNSUPPORTED_MEDIA_TYPE


@pytest.mark.asyncio
async def test_banner_valido_upload_sucesso_e_presigned_url():
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        _, token = await criar_usuario_e_token(client, "orgbanner@teste.com")
        evento = await criar_evento_helper(client, token)

        img_bytes = gerar_imagem_bytes("JPEG")
        res = await client.post(
            f"/eventos/{evento['id']}/banner",
            files={"arquivo": ("banner.jpg", img_bytes, "image/jpeg")},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert res.status_code == status.HTTP_200_OK
        data = res.json()
        assert data["banner_key"] is not None
        assert data["banner_key"].startswith(f"eventos/{evento['id']}/banner-")
        assert data["banner_url"] is not None
        assert "http" in data["banner_url"]

        storage = get_storage_client()
        head = storage.head_object(
            Bucket=settings.storage_bucket_banners, Key=data["banner_key"]
        )
        assert head["ContentLength"] == len(img_bytes)

        async with httpx.AsyncClient() as http_client:
            download_res = await http_client.get(data["banner_url"])
            assert download_res.status_code == 200
            assert download_res.content == img_bytes


@pytest.mark.asyncio
async def test_segundo_upload_remove_objeto_antigo():
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        _, token = await criar_usuario_e_token(client, "orgdois@teste.com")
        evento = await criar_evento_helper(client, token)

        img1 = gerar_imagem_bytes("PNG")
        res1 = await client.post(
            f"/eventos/{evento['id']}/banner",
            files={"arquivo": ("banner1.png", img1, "image/png")},
            headers={"Authorization": f"Bearer {token}"},
        )
        key1 = res1.json()["banner_key"]

        img2 = gerar_imagem_bytes("JPEG")
        res2 = await client.post(
            f"/eventos/{evento['id']}/banner",
            files={"arquivo": ("banner2.jpg", img2, "image/jpeg")},
            headers={"Authorization": f"Bearer {token}"},
        )
        key2 = res2.json()["banner_key"]
        assert key1 != key2

        storage = get_storage_client()
        head2 = storage.head_object(Bucket=settings.storage_bucket_banners, Key=key2)
        assert head2["ContentLength"] == len(img2)

        with pytest.raises(ClientError):
            storage.head_object(Bucket=settings.storage_bucket_banners, Key=key1)


# =========================================================================
# 5B: Valkey — Ranking Em Alta, Rate Limiting e Degradação Graciosa
# =========================================================================


@pytest.mark.asyncio
async def test_ranking_em_alta_ordena_por_visualizacoes_e_compras():
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        _, token_org = await criar_usuario_e_token(client, "orgtrend@teste.com")
        _, token_user = await criar_usuario_e_token(
            client, "usertrend@teste.com", papel="user"
        )
        ev1 = await criar_evento_helper(client, token_org, nome="Evento Menos Visto")
        ev2 = await criar_evento_helper(client, token_org, nome="Evento Mais Popular")

        # 1 visualização em ev1 (+1)
        await client.get(f"/eventos/{ev1['id']}")

        # 1 visualização (+1) + 1 compra (+5) em ev2 = 6 pontos
        await client.get(f"/eventos/{ev2['id']}")
        r_buy = await client.post(
            f"/eventos/{ev2['id']}/ingressos",
            headers={"Authorization": f"Bearer {token_user}"},
        )
        assert r_buy.status_code == status.HTTP_201_CREATED

        res_trending = await client.get("/eventos/em-alta?limit=5")
        assert res_trending.status_code == status.HTTP_200_OK
        items = res_trending.json()["items"]
        assert len(items) == 2
        assert items[0]["id"] == ev2["id"]
        assert items[0]["popularidade"] == 6.0
        assert items[1]["id"] == ev1["id"]
        assert items[1]["popularidade"] == 1.0

        # Soft delete remove o evento do ranking
        await client.delete(
            f"/eventos/{ev2['id']}",
            headers={"Authorization": f"Bearer {token_org}"},
        )
        res_after = await client.get("/eventos/em-alta?limit=5")
        ids_after = [it["id"] for it in res_after.json()["items"]]
        assert ev2["id"] not in ids_after
        assert ev1["id"] in ids_after


@pytest.mark.asyncio
async def test_rate_limit_auth_retorna_429_com_headers():
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        with patch.object(settings, "RATE_LIMIT_AUTH_PER_MINUTE", 2):
            for _ in range(2):
                r = await client.post(
                    "/auth/login",
                    json={"email": "naoexiste@teste.com", "senha": "errada"},
                )
                assert r.status_code == status.HTTP_401_UNAUTHORIZED
                assert r.headers.get("X-RateLimit-Limit") == "2"

            blocked = await client.post(
                "/auth/login",
                json={"email": "naoexiste@teste.com", "senha": "errada"},
            )
            assert blocked.status_code == status.HTTP_429_TOO_MANY_REQUESTS
            assert blocked.headers.get("X-RateLimit-Remaining") == "0"
            assert int(blocked.headers.get("Retry-After", "0")) >= 1
            assert blocked.json()["detail"]["codigo"] == "RATE_LIMIT_EXCEDIDO"


@pytest.mark.asyncio
async def test_cache_parado_degrada_graciosamente_e_health_ready_indica_erro():
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        _, token = await criar_usuario_e_token(client, "orgcachefora@teste.com")
        evento = await criar_evento_helper(client, token)
        ev_id = evento["id"]

        with patch("src.core.cache.get_cache_client") as mock_get_cache, patch(
            "src.core.trending.get_cache_client", return_value=mock_get_cache.return_value
        ), patch(
            "src.core.rate_limit.get_cache_client", return_value=mock_get_cache.return_value
        ):
            mock_cache = mock_get_cache.return_value
            mock_cache.get.side_effect = RedisError("Connection refused")
            mock_cache.set.side_effect = RedisError("Connection refused")
            mock_cache.zincrby.side_effect = RedisError("Connection refused")
            mock_cache.incr.side_effect = RedisError("Connection refused")
            mock_cache.ping.side_effect = RedisError("Connection refused")

            res = await client.get(f"/eventos/{ev_id}")
            assert res.status_code == 200
            assert res.json()["nome"] == evento["nome"]

            hr = await client.get("/health/ready")
            assert hr.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
            dados_hr = hr.json()
            assert dados_hr["status"] == "unhealthy"
            assert dados_hr["valkey"] == "error"
            assert dados_hr["postgres"] == "ok"


# =========================================================================
# 5C: DynamoDB — Conteúdo Rico / Schemaless do Evento
# =========================================================================


@pytest.mark.asyncio
async def test_conteudo_rico_evento_padrao_vazio_e_crud_por_dono():
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        _, token_dono = await criar_usuario_e_token(client, "orgcont@teste.com")
        _, token_outro = await criar_usuario_e_token(client, "outrocont@teste.com")
        evento = await criar_evento_helper(client, token_dono, nome="Festival Cloud")
        ev_id = evento["id"]

        # GET inicial retorna estrutura vazia padrão
        r_empty = await client.get(f"/eventos/{ev_id}/conteudo")
        assert r_empty.status_code == status.HTTP_200_OK
        assert r_empty.json()["tags"] == []
        assert r_empty.json()["programacao"] == []
        assert r_empty.json()["faq"] == []
        assert r_empty.json()["regras"] == []
        assert r_empty.json()["campos_extras"] == {}

        payload = {
            "tags": ["Cloud", "DevOps", "Ao Vivo"],
            "programacao": [
                {"horario": "18:00", "titulo": "Credenciamento", "descricao": "Hall principal"},
                {"horario": "19:30", "titulo": "Keynote de Abertura"},
            ],
            "faq": [
                {"pergunta": "Há estacionamento?", "resposta": "Sim, gratuito no local."}
            ],
            "regras": ["Classificação 16 anos", "Acessibilidade para cadeirantes"],
            "campos_extras": {
                "Dress code": "Casual",
                "Transmissão": "Presencial",
            },
        }

        # Outro organizador não pode editar -> 403
        r_forbidden = await client.put(
            f"/eventos/{ev_id}/conteudo",
            json=payload,
            headers={"Authorization": f"Bearer {token_outro}"},
        )
        assert r_forbidden.status_code == status.HTTP_403_FORBIDDEN

        # Dono salva o documento flexível no DynamoDB
        r_put = await client.put(
            f"/eventos/{ev_id}/conteudo",
            json=payload,
            headers={"Authorization": f"Bearer {token_dono}"},
        )
        assert r_put.status_code == status.HTTP_200_OK
        saved = r_put.json()
        assert saved["evento_id"] == ev_id
        assert saved["tags"] == ["Cloud", "DevOps", "Ao Vivo"]
        assert len(saved["programacao"]) == 2
        assert saved["faq"][0]["pergunta"] == "Há estacionamento?"
        assert saved["campos_extras"]["Dress code"] == "Casual"
        assert saved["atualizado_em"] is not None

        # GET público retorna exatamente o documento salvo
        r_get = await client.get(f"/eventos/{ev_id}/conteudo")
        assert r_get.status_code == status.HTTP_200_OK
        assert r_get.json() == saved


# =========================================================================
# Health Ready
# =========================================================================


@pytest.mark.asyncio
async def test_health_ready():
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        res_ready = await client.get("/health/ready")
        assert res_ready.status_code == 200
        dados = res_ready.json()
        assert dados["status"] == "ready"
        assert dados["postgres"] == "ok"
        assert dados["valkey"] == "ok"
        assert dados["dynamodb"] == "ok"
