from datetime import datetime, timezone
from typing import Optional
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator


class EventoBase(BaseModel):
    nome: str = Field(..., min_length=1, max_length=150, description="Nome do evento")
    descricao: Optional[str] = Field(None, description="Descrição detalhada do evento")
    local: str = Field(..., min_length=1, max_length=150, description="Local onde ocorrerá o evento")
    data: AwareDatetime = Field(
        ...,
        description="Data e hora da realização com fuso horário obrigatório (ISO 8601)",
    )
    total_ingressos: int = Field(..., gt=0, description="Quantidade total de ingressos à venda")
    banner_key: Optional[str] = Field(None, max_length=255, description="Chave do banner no object storage")


# schema para criar evento (POST /eventos)
class EventoCreate(EventoBase):
    @field_validator("data")
    @classmethod
    def validar_data_futura(cls, v: datetime) -> datetime:
        if v <= datetime.now(timezone.utc):
            raise ValueError("A data do evento deve ser futura")
        return v


# schema para atualizar evento (PUT /eventos/{id})
class EventoUpdate(BaseModel):
    nome: Optional[str] = Field(None, min_length=1, max_length=150)
    descricao: Optional[str] = None
    local: Optional[str] = Field(None, min_length=1, max_length=150)
    data: Optional[AwareDatetime] = None
    banner_key: Optional[str] = Field(None, max_length=255)

    # Rejeita campos extras, como a tentativa de alterar total_ingressos na v1
    model_config = ConfigDict(extra="forbid")

    @field_validator("data")
    @classmethod
    def validar_data_futura(cls, v: Optional[datetime]) -> Optional[datetime]:
        if v is not None and v <= datetime.now(timezone.utc):
            raise ValueError("A data do evento deve ser futura")
        return v


class MeuIngressoResumo(BaseModel):
    id: int
    status: str

    model_config = ConfigDict(from_attributes=True)


# schema para serializar a resposta (GET, POST, PUT)
class EventoResponse(EventoBase):
    id: int
    organizador_id: int
    ingressos_disponiveis: int
    banner_url: Optional[str] = None
    meu_ingresso: Optional[MeuIngressoResumo] = None
    ativo: bool
    criado_em: datetime
    atualizado_em: datetime

    model_config = ConfigDict(from_attributes=True)


# envelope para listagem paginada (GET /eventos e GET /eventos/meus)
class EventoPagina(BaseModel):
    items: list[EventoResponse]
    total: int
    limit: int
    offset: int


class EventoTrendingItem(EventoResponse):
    popularidade: float = Field(0.0, ge=0.0, description="Pontuação de popularidade no ranking em alta")


class EventoTrendingResponse(BaseModel):
    items: list[EventoTrendingItem]


class ProgramacaoItem(BaseModel):
    horario: str = Field(..., min_length=1, max_length=40, description="Horário ou bloco (ex: 19:00)")
    titulo: str = Field(..., min_length=1, max_length=150, description="Título da atração ou atividade")
    descricao: Optional[str] = Field(None, max_length=500, description="Detalhes opcionais")


class FaqItem(BaseModel):
    pergunta: str = Field(..., min_length=1, max_length=250)
    resposta: str = Field(..., min_length=1, max_length=1000)


class EventoConteudoUpsert(BaseModel):
    tags: list[str] = Field(default_factory=list, max_length=20)
    programacao: list[ProgramacaoItem] = Field(default_factory=list, max_length=50)
    faq: list[FaqItem] = Field(default_factory=list, max_length=30)
    regras: list[str] = Field(default_factory=list, max_length=30)
    campos_extras: dict[str, str] = Field(default_factory=dict)

    @field_validator("tags", "regras")
    @classmethod
    def limpar_lista_strings(cls, v: list[str]) -> list[str]:
        return [item.strip() for item in v if item and item.strip()]

    @field_validator("campos_extras")
    @classmethod
    def limpar_campos_extras(cls, v: dict[str, str]) -> dict[str, str]:
        limpo: dict[str, str] = {}
        for chave, valor in v.items():
            c = chave.strip()
            val = valor.strip()
            if c and val:
                limpo[c] = val
        return limpo


class EventoConteudoResponse(EventoConteudoUpsert):
    evento_id: int
    atualizado_em: Optional[str] = None
