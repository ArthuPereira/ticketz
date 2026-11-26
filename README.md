# Ticketz - Plataforma de Venda e Emissão de Ingressos

Arquitetura completa de venda e emissão assíncrona de ingressos executando via **Docker Compose** com ferramentas **Open Source** (**PostgreSQL**, **Valkey**, **RabbitMQ**, **Garage**) e **DynamoDB Local** (único serviço AWS em uso) para conteúdo rico/schemaless de eventos.

## Arquitetura dos Serviços

| Componente | Tecnologia (Docker) | Papel na Solução | Porta Padrão |
| :--- | :--- | :--- | :--- |
| **Interface Web & API** | **FastAPI + React SPA (`ticketz-api`)** | Serve o frontend compilado (`frontend/dist`) e os endpoints REST na mesma origem. | `8000` |
| **Worker Assíncrono** | **Python Worker (`ticketz-worker`)** | Consome eventos de compra no RabbitMQ, gera o PDF com QR Code, envia ao Garage e atualiza o status no PostgreSQL. | - |
| **Banco Relacional** | **PostgreSQL 16 (`postgres:16-alpine`)** | Persistência transacional (ACID) de usuários, eventos e ingressos com controle de concorrência. | `5432` |
| **Cache, Ranking & Rate Limit** | **Valkey 8 (`valkey/valkey:8-alpine`)** | Cache-aside interno, ranking **"Em Alta"** em tempo real (Sorted Sets) e **Rate Limiting** distribuído por rota. | `6379` |
| **Mensageria e Filas** | **RabbitMQ 4 (`rabbitmq:4-management-alpine`)** | Exchange `ticketz.tickets`, fila principal `ticketz.ticket.processing`, controle de retries (`x-attempt`) e DLQ (`ticketz.ticket.processing.dlq`). | `5672` / `15672` (UI) |
| **Object Storage** | **Garage (`dxflrs/garage:v1.0.1`)** | Armazenamento de objetos open-source para banners de eventos e PDFs de ingressos com presigned URLs. | `3900` (API) / `3903` (Admin) / `3909` (Web UI) |
| **Conteúdo Rico (NoSQL)** | **DynamoDB Local (`amazon/dynamodb-local`)** | Único serviço AWS em uso: armazena documentos flexíveis/schemaless por evento (`ticketz-event-content`: tags, programação, FAQ, regras e campos extras). | `8001` (`8000` interno) |

```mermaid
graph TD
    User([Usuário / Navegador HTTP]) -->|Porta 8000| API["Container: ticketz-api (FastAPI + Frontend SPA)"]

    subgraph Docker_Compose ["Ambiente Docker Compose"]
        API -->|SQL Asyncpg| Postgres[(PostgreSQL 16)]
        API -->|Cache / Trending / Rate Limit| Valkey[(Valkey 8)]
        API -->|Publica Evento AMQP| RMQ_Ex["RabbitMQ Exchange (ticketz.tickets)"]
        RMQ_Ex -->|Routing Key: ticket.purchased| RMQ_Q["RabbitMQ Queue (ticketz.ticket.processing)"]
        RMQ_Q -.->|Excedeu Retries| RMQ_DLQ["RabbitMQ DLQ (ticketz.ticket.processing.dlq)"]
        RMQ_Q -->|Consome Mensagem| Worker["Container: ticketz-worker"]
        API -->|Upload Banner / Presigned URL| Garage["Garage Object Storage"]
        Worker -->|Upload PDF QR Code| Garage
        Worker -->|Atualiza Status READY/FAILED| Postgres
        API -->|Conteúdo Rico Schemaless| DynamoDB[(DynamoDB Local)]
    end
```

---

## Estrutura do Projeto

```
├── Dockerfile               # Multi-stage build (Frontend Node 22 + Backend/Worker Python 3.12)
├── docker-compose.yml       # Orquestração completa dos containers de infra e aplicação
├── docker/
│   └── garage/              # Configuração (garage.toml) e script de bootstrap (init.py) do Garage
├── .env.example             # Variáveis de ambiente padrão para execução local e via Docker
├── pyproject.toml           # Dependências Python gerenciadas pelo uv
├── alembic.ini              # Configuração do Alembic
├── migrations/              # Migrações do banco de dados relacional (PostgreSQL)
├── src/
│   ├── main.py              # Ponto de entrada da API FastAPI e entrega da SPA
│   ├── health.py            # Endpoints /health e /health/ready
│   ├── core/
│   │   ├── settings.py      # Configurações via variáveis de ambiente
│   │   ├── database.py      # Conexão assíncrona com PostgreSQL (SQLAlchemy + asyncpg)
│   │   ├── models.py        # Modelos relacionais (Usuario, Evento, Ingresso)
│   │   ├── cache.py         # Cliente Valkey e cache-aside interno
│   │   ├── trending.py      # Ranking "Em Alta" via Sorted Sets no Valkey
│   │   ├── rate_limit.py    # Rate Limiting distribuído por rota no Valkey (fail-open)
│   │   ├── queue.py         # Publicação e topologia AMQP no RabbitMQ
│   │   ├── storage.py       # Cliente Garage para banners, PDFs e presigned URLs
│   │   ├── dynamodb.py      # Cliente DynamoDB (único serviço AWS em uso)
│   │   └── event_content.py # Persistência do conteúdo rico de eventos no DynamoDB
│   ├── auth/                # Autenticação JWT, rate limit e controle de acesso
│   ├── evento/              # Gestão de eventos, ranking em alta, conteúdo rico e upload de banners
│   └── ingresso/            # Compra atômica com rate limit, listagem, download e reprocessamento
├── worker/
│   ├── __main__.py          # Loop de consumo RabbitMQ, retry com x-attempt, DLQ e reconciliação
│   ├── handler.py           # Processamento de ingresso, upload de PDF e atualização de status
│   └── pdf.py               # Geração do PDF em memória com QR Code
├── frontend/                # Aplicação React + TypeScript + Vite
└── tests/                   # Suíte de testes automatizados (Pytest + Locust)
```

---

## Pré-requisitos

- **Docker** e **Docker Compose**
- **Python 3.12+** e **[uv](https://github.com/astral-sh/uv)** *(apenas para desenvolvimento híbrido ou execução de testes no host)*
- **Node.js 22+** *(apenas para desenvolvimento local do frontend fora do Docker)*

---

## Subindo o Ambiente (Passo a Passo)

### Modo Completo via Docker Compose (Recomendado)

#### 1. Configurar Variáveis de Ambiente
Copie o arquivo de exemplo para criar o seu `.env`:
```bash
cp .env.example .env
```

#### 2. Construir e Subir Todos os Containers
```bash
docker compose up -d --build
```
O Docker Compose irá:
- Subir **PostgreSQL**, **Valkey**, **RabbitMQ**, **Garage** e **DynamoDB Local**;
- Executar o container `garage-init` para configurar automaticamente o layout single-node do Garage, importar a chave de acesso e criar o bucket `ticketz-files-local`;
- Compilar o frontend React (`frontend/dist`) e construir as imagens de `api` e `worker`;
- Executar `alembic upgrade head`, iniciar a API (`ticketz-api`) na porta `8000`, provisionar a tabela `ticketz-event-content` no DynamoDB e iniciar o worker (`ticketz-worker`).

#### 3. Verificar Status dos Containers
```bash
docker compose ps
```

#### 4. Acessar a Plataforma
- **Aplicação Web (Frontend + API)**: `http://localhost:8000`
- **Documentação Swagger UI**: `http://localhost:8000/docs`
- **Health & Readiness Check**: `http://localhost:8000/health/ready`
- **Painel de Gerenciamento do RabbitMQ**: `http://localhost:15672` (usuário: `guest`, senha: `guest`)
- **Painel Web do Garage (Buckets e Arquivos)**: `http://localhost:3909`

---

### Modo Híbrido (Infra no Docker + Aplicação no Host)

Caso queira rodar apenas os serviços de infraestrutura no Docker e executar API, Worker e Frontend diretamente na sua máquina:

1. **Subir apenas a infraestrutura**:
   ```bash
   docker compose up -d postgres valkey rabbitmq garage garage-init garage-webui dynamodb
   ```

2. **Executar as migrações do banco relacional (Alembic)**:
   ```bash
   uv run alembic upgrade head
   ```

3. **Iniciar API, Worker e Frontend em terminais separados**:
   ```bash
   # Terminal 1 - API (FastAPI / Uvicorn)
   uv run uvicorn src.main:app --reload

   # Terminal 2 - Worker Assíncrono
   uv run python -m worker

   # Terminal 3 - Frontend (Vite dev server em http://localhost:5173)
   cd frontend
   npm install
   npm run dev
   ```

---

## Validação End-to-End e Inspeção dos Serviços

### 1. Health & Readiness Check
```bash
# Liveness check
curl http://localhost:8000/health
# Retorno esperado: {"status":"ok"}

# Readiness check (valida conectividade com PostgreSQL, Valkey e DynamoDB)
curl http://localhost:8000/health/ready
# Retorno esperado: {"status":"ready","postgres":"ok","valkey":"ok","dynamodb":"ok"}
```

### 2. Fluxo Completo da Aplicação
1. **Organizador cria evento e conteúdo rico**:
   - Cria o evento (persistido no **PostgreSQL**) e envia o banner (armazenado no **Garage**).
   - Em **Gerenciar eventos → Conteúdo**, adiciona tags, programação/lineup, FAQ, regras e campos extras (`PUT /eventos/{id}/conteudo`), salvos como documento schemaless no **DynamoDB Local**.
2. **Vitrine e Ranking "Em Alta"**:
   - Cada acesso aos detalhes do evento (`GET /eventos/{id}`) soma **+1 ponto** e cada compra soma **+5 pontos** no Sorted Set `eventos:trending` do **Valkey**.
   - A seção **Em alta** da página inicial consome `GET /eventos/em-alta?limit=5`.
3. **Compra Assíncrona e Proteção contra Rajadas**:
   - Rotas críticas (`/auth/login`, `/auth/register`, compra de ingresso e upload de banner) são protegidas por **Rate Limiting** no **Valkey**, retornando HTTP `429` com headers `X-RateLimit-Limit`, `X-RateLimit-Remaining` e `Retry-After`.
   - Ao comprar, a API registra o ingresso como `PENDING` no **PostgreSQL** e publica uma mensagem no **RabbitMQ**.
   - O `ticketz-worker` consome a fila, gera o PDF com QR Code, envia o arquivo ao **Garage** e atualiza o status para `READY`.
   - O usuário baixa o PDF via presigned URL temporária gerada pelo **Garage**.

### 3. Comandos para Inspecionar Cada Serviço

#### Valkey (Cache, Ranking "Em Alta" e Rate Limiting)
```bash
# Listar todas as chaves armazenadas no Valkey
docker compose exec valkey valkey-cli KEYS "*"

# Consultar o ranking "Em Alta" (Sorted Set com IDs e pontuações)
docker compose exec valkey valkey-cli ZREVRANGE eventos:trending 0 -1 WITHSCORES

# Consultar o ranking via API
curl "http://localhost:8000/eventos/em-alta?limit=5"

# Ver chaves ativas de Rate Limiting e tempo restante (TTL em segundos)
docker compose exec valkey valkey-cli KEYS "ratelimit:*"
docker compose exec valkey valkey-cli TTL "ratelimit:auth_login:ip:172.20.0.1"
```

#### RabbitMQ (Filas, Exchange e DLQ)
- **Interface Web**: acesse `http://localhost:15672` (`guest` / `guest`) → aba **Queues and Streams** para visualizar `ticketz.ticket.processing` e `ticketz.ticket.processing.dlq`, além da exchange `ticketz.tickets`.
- **Via terminal**:
  ```bash
  # Listar filas e quantidade de mensagens pendentes
  docker compose exec rabbitmq rabbitmqctl list_queues name messages messages_ready messages_unacknowledged

  # Listar exchanges configuradas
  docker compose exec rabbitmq rabbitmqctl list_exchanges name type
  ```

#### Garage (Banners e PDFs de Ingressos)
- **Interface Web (`garage-webui`)**: acesse `http://localhost:3909` → menu **Buckets** → **`ticketz-files-local`** → aba **Browse** para navegar visualmente pelas pastas (`banners/`, `tickets/`), visualizar detalhes e baixar os arquivos.
- **Via terminal**:
  ```bash
  # Verificar status do cluster Garage e buckets provisionados
  docker compose exec garage /garage status
  docker compose exec garage /garage bucket list
  docker compose exec garage /garage bucket info ticketz-files-local

  # Listar todos os objetos (banners e PDFs) salvos no bucket
  docker compose exec api python -c "from src.core.storage import get_storage_client; from src.core.settings import settings; resp = get_storage_client().list_objects_v2(Bucket=settings.STORAGE_BUCKET); print('\n'.join(f\"{o['Key']} ({o['Size']} bytes)\" for o in resp.get('Contents', [])) or 'Bucket vazio')"
  ```

#### DynamoDB Local (Conteúdo Rico de Eventos)
```bash
# Listar tabelas no DynamoDB Local
docker compose exec api python -c "from src.core.dynamodb import get_dynamodb_client; print(get_dynamodb_client().list_tables()['TableNames'])"

# Inspecionar todos os documentos de conteúdo rico salvos em ticketz-event-content
docker compose exec api python -c "import json; from src.core.dynamodb import get_dynamodb_resource; from src.core.event_content import from_dynamodb_friendly; from src.core.settings import settings; items = get_dynamodb_resource().Table(settings.DYNAMODB_TABLE).scan().get('Items', []); print(json.dumps(from_dynamodb_friendly(items), indent=2, ensure_ascii=False))"
```

#### PostgreSQL (Usuários, Eventos e Ingressos)
```bash
# Consultar eventos e estoque
docker compose exec postgres psql -U appuser -d appdb -c "SELECT id, nome, ingressos_disponiveis, total_ingressos, ativo FROM eventos;"

# Consultar ingressos emitidos e status do worker
docker compose exec postgres psql -U appuser -d appdb -c "SELECT id, evento_id, usuario_id, status, pdf_key FROM ingressos;"
```

#### Logs da API e do Worker em Tempo Real
```bash
docker compose logs -f api worker
```

---

## Executando os Testes Automatizados

### Backend (Pytest)
Com os containers de infraestrutura rodando (`postgres`, `valkey`, `rabbitmq`, `garage`, `dynamodb`):
```bash
uv run pytest -v
```

### Frontend (Vitest, ESLint e Build)
```bash
cd frontend
npm install
npm run test
npm run lint
npm run build
```

### Teste de Carga (Locust)
O arquivo `tests/load/locustfile.py` simula compradores navegando na vitrine, consultando o ranking **Em Alta** (`GET /eventos/em-alta`), detalhes (`GET /eventos/{id}`), conteúdo rico no DynamoDB (`GET /eventos/{id}/conteudo`), comprando ingressos e solicitando downloads de PDF.

#### Ajuste do Rate Limiting antes do Teste de Carga
Por padrão, a API protege cadastro/login (`10 req/min` por IP) e compras (`15 req/min` por usuário) usando o Valkey. Como todos os usuários simulados pelo Locust na máquina local compartilham o mesmo IP, ajuste o `.env` conforme o cenário desejado:

- **Para testar vazão/estresse sem bloqueios (`429`)**:
  1. Edite o `.env` e desabilite o rate limit (ou aumente os limites):
     ```env
     RATE_LIMIT_ENABLED=false
     # Ou mantenha true com limites altos:
     # RATE_LIMIT_AUTH_PER_MINUTE=1000
     # RATE_LIMIT_PURCHASE_PER_MINUTE=1000
     ```
  2. Recrie apenas o container `api` para aplicar as novas variáveis:
     ```bash
     docker compose up -d api
     ```
- **Para testar a proteção contra rajadas (Rate Limiting em ação)**:
  - Mantenha `RATE_LIMIT_ENABLED=true` no `.env` com os limites padrão.

#### Executando o Locust (Passo a Passo com Interface Gráfica)

1. **Inicie o servidor do Locust** (com a stack rodando em `http://localhost:8000`):
   ```bash
   # Via uv no host:
   uv run locust -f tests/load/locustfile.py --host http://localhost:8000

   # Ou via Docker Compose (sem depender do Python local):
   docker compose --profile load up --build locust
   ```

2. **Acesse a Interface Web do Locust no navegador**:
   - Abra **`http://localhost:8089`**

3. **Configure e inicie o teste na tela inicial**:
   - **Number of users (peak concurrency)**: quantidade de usuários simultâneos (ex.: `50` ou `250`).
   - **Ramp up (users started/second)**: taxa de entrada de novos usuários por segundo (ex.: `10` ou `25`).
   - **Host**: já virá preenchido automaticamente (`http://localhost:8000` via `uv` ou `http://api:8000` via Docker).
   - Clique em **Start** (ou **Start swarming**).
   - *(O script cria automaticamente eventos com estoque alto caso o banco tenha menos de 5.000 ingressos disponíveis e passa a simular vitrine, ranking Em Alta, conteúdo rico no DynamoDB, compra assíncrona via RabbitMQ e download de PDFs no Garage).*

4. **Acompanhe as métricas em tempo real**:
   - **Statistics**: RPS (requisições/segundo), tempo médio/mediano/p95 de resposta por rota e total de requisições.
   - **Charts**: gráficos em tempo real de RPS, tempo de resposta (ms) e número de usuários ativos.
   - **Failures / Exceptions**: eventuais falhas inesperadas (respostas `409` de ingresso esgotado/duplicado e `429` de Rate Limit já são tratadas pelo script como comportamento esperado da regra de negócio).

5. **Modo Headless (Opcional — sem interface gráfica, direto no terminal)**:
   ```bash
   USE_AUTO_SCALING_SHAPE=1 uv run locust -f tests/load/locustfile.py --host http://localhost:8000 --headless
   ```

> Ao finalizar o teste de estresse, lembre-se de voltar `RATE_LIMIT_ENABLED=true` no `.env` e rodar `docker compose up -d api`.

---

## Parando e Limpando o Ambiente

```bash
# Parar e remover os containers preservando os dados
docker compose down

# Parar, remover containers e zerar todos os volumes (PostgreSQL, Valkey, RabbitMQ e Garage)
docker compose down -v
```
