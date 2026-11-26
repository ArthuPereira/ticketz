import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  ArrowLeft,
  FileText,
  Plus,
  Save,
  SearchX,
  Trash2,
} from 'lucide-react'
import { useEffect, useState, type FormEvent } from 'react'
import { Link, useParams } from 'react-router-dom'

import { getEventContent, saveEventContent } from '../../api/eventos.api'
import { eventKeys } from '../../app/queryKeys'
import { Alert } from '../../components/common/Alert'
import { Button } from '../../components/common/Button'
import { ErrorState } from '../../components/common/ErrorState'
import { LoadingSpinner } from '../../components/common/LoadingSpinner'
import { PagePlaceholder } from '../../components/common/PagePlaceholder'
import type { EventFaqItem, EventScheduleItem } from '../../types/events'
import { getUserErrorMessage } from '../../utils/errors'
import styles from './EventContentPage.module.css'

interface ExtraFieldRow {
  chave: string
  valor: string
}

export function EventContentPage() {
  const { id } = useParams()
  const eventId = Number(id)
  const hasValidId = Number.isSafeInteger(eventId) && eventId > 0
  const queryClient = useQueryClient()

  const [tagsText, setTagsText] = useState('')
  const [programacao, setProgramacao] = useState<EventScheduleItem[]>([])
  const [faq, setFaq] = useState<EventFaqItem[]>([])
  const [regras, setRegras] = useState<string[]>([])
  const [extras, setExtras] = useState<ExtraFieldRow[]>([])
  const [feedback, setFeedback] = useState<{
    type: 'error' | 'success'
    message: string
  } | null>(null)

  const contentQuery = useQuery({
    enabled: hasValidId,
    queryFn: ({ signal }) => getEventContent(eventId, signal),
    queryKey: eventKeys.content(eventId),
  })

  useEffect(() => {
    if (!contentQuery.data) {
      return
    }
    setTagsText(contentQuery.data.tags.join(', '))
    setProgramacao(contentQuery.data.programacao)
    setFaq(contentQuery.data.faq)
    setRegras(contentQuery.data.regras)
    setExtras(
      Object.entries(contentQuery.data.campos_extras).map(([chave, valor]) => ({
        chave,
        valor,
      })),
    )
  }, [contentQuery.data])

  const saveMutation = useMutation({
    mutationFn: () => {
      const tags = tagsText
        .split(',')
        .map((tag) => tag.trim())
        .filter(Boolean)
      const cleanSchedule = programacao
        .filter((item) => item.horario.trim() && item.titulo.trim())
        .map((item) => ({
          descricao: item.descricao?.trim() || null,
          horario: item.horario.trim(),
          titulo: item.titulo.trim(),
        }))
      const cleanFaq = faq
        .filter((item) => item.pergunta.trim() && item.resposta.trim())
        .map((item) => ({
          pergunta: item.pergunta.trim(),
          resposta: item.resposta.trim(),
        }))
      const cleanRules = regras.map((r) => r.trim()).filter(Boolean)
      const camposExtras: Record<string, string> = {}
      for (const row of extras) {
        const chave = row.chave.trim()
        const valor = row.valor.trim()
        if (chave && valor) {
          camposExtras[chave] = valor
        }
      }

      return saveEventContent(eventId, {
        campos_extras: camposExtras,
        faq: cleanFaq,
        programacao: cleanSchedule,
        regras: cleanRules,
        tags,
      })
    },
    onError: (error) => {
      setFeedback({ message: getUserErrorMessage(error), type: 'error' })
    },
    onSuccess: (saved) => {
      queryClient.setQueryData(eventKeys.content(eventId), saved)
      setFeedback({
        message: 'Conteúdo do evento salvo com sucesso no DynamoDB.',
        type: 'success',
      })
    },
  })

  if (!hasValidId) {
    return (
      <PagePlaceholder
        actions={<Link to="/organizador/eventos">Voltar para meus eventos</Link>}
        description="O evento solicitado não foi encontrado."
        eyebrow="Conteúdo indisponível"
        icon={SearchX}
        title="Evento inválido"
      />
    )
  }

  if (contentQuery.isPending) {
    return <LoadingSpinner fullPage label="Carregando conteúdo do evento" />
  }

  if (contentQuery.isError && !contentQuery.data) {
    return (
      <ErrorState
        description={getUserErrorMessage(contentQuery.error)}
        onRetry={() => void contentQuery.refetch()}
        title="Não foi possível carregar o conteúdo do evento"
      />
    )
  }

  function handleSubmit(event: FormEvent) {
    event.preventDefault()
    setFeedback(null)
    saveMutation.mutate()
  }

  return (
    <section aria-labelledby="content-title" className={styles.page}>
      <Link className={styles.backLink} to="/organizador/eventos">
        <ArrowLeft aria-hidden="true" size={18} />
        Voltar para meus eventos
      </Link>

      <div className={styles.heading}>
        <span aria-hidden="true" className={styles.headingIcon}>
          <FileText size={26} />
        </span>
        <div>
          <p>Conteúdo flexível (DynamoDB)</p>
          <h1 id="content-title">Conteúdo do evento #{eventId}</h1>
          <span>
            Adicione tags, programação, FAQ, regras e campos personalizados exibidos na
            página pública do evento.
          </span>
        </div>
      </div>

      {feedback && <Alert variant={feedback.type}>{feedback.message}</Alert>}

      <form className={styles.form} onSubmit={handleSubmit}>
        <fieldset className={styles.section}>
          <legend>Tags</legend>
          <label className={styles.field}>
            <span>Separadas por vírgula (ex: Música, Ao Vivo, Fortaleza)</span>
            <input
              onChange={(e) => setTagsText(e.target.value)}
              placeholder="Música, Tecnologia, Presencial"
              type="text"
              value={tagsText}
            />
          </label>
        </fieldset>

        <fieldset className={styles.section}>
          <div className={styles.sectionHeader}>
            <legend>Programação / Lineup</legend>
            <Button
              onClick={() =>
                setProgramacao((current) => [
                  ...current,
                  { descricao: '', horario: '', titulo: '' },
                ])
              }
              type="button"
              variant="secondary"
            >
              <Plus aria-hidden="true" size={16} /> Adicionar item
            </Button>
          </div>
          {programacao.map((item, index) => (
            <div className={styles.rowCard} key={index}>
              <div className={styles.twoCols}>
                <label className={styles.field}>
                  <span>Horário</span>
                  <input
                    onChange={(e) =>
                      setProgramacao((curr) =>
                        curr.map((it, idx) =>
                          idx === index ? { ...it, horario: e.target.value } : it,
                        ),
                      )
                    }
                    placeholder="19:00"
                    type="text"
                    value={item.horario}
                  />
                </label>
                <label className={styles.field}>
                  <span>Título</span>
                  <input
                    onChange={(e) =>
                      setProgramacao((curr) =>
                        curr.map((it, idx) =>
                          idx === index ? { ...it, titulo: e.target.value } : it,
                        ),
                      )
                    }
                    placeholder="Abertura dos portões"
                    type="text"
                    value={item.titulo}
                  />
                </label>
              </div>
              <label className={styles.field}>
                <span>Descrição (opcional)</span>
                <input
                  onChange={(e) =>
                    setProgramacao((curr) =>
                      curr.map((it, idx) =>
                        idx === index ? { ...it, descricao: e.target.value } : it,
                      ),
                    )
                  }
                  placeholder="Detalhes da atração ou palco"
                  type="text"
                  value={item.descricao ?? ''}
                />
              </label>
              <Button
                onClick={() =>
                  setProgramacao((curr) => curr.filter((_, idx) => idx !== index))
                }
                type="button"
                variant="ghost"
              >
                <Trash2 aria-hidden="true" size={16} /> Remover
              </Button>
            </div>
          ))}
        </fieldset>

        <fieldset className={styles.section}>
          <div className={styles.sectionHeader}>
            <legend>Perguntas frequentes (FAQ)</legend>
            <Button
              onClick={() =>
                setFaq((current) => [...current, { pergunta: '', resposta: '' }])
              }
              type="button"
              variant="secondary"
            >
              <Plus aria-hidden="true" size={16} /> Adicionar pergunta
            </Button>
          </div>
          {faq.map((item, index) => (
            <div className={styles.rowCard} key={index}>
              <label className={styles.field}>
                <span>Pergunta</span>
                <input
                  onChange={(e) =>
                    setFaq((curr) =>
                      curr.map((it, idx) =>
                        idx === index ? { ...it, pergunta: e.target.value } : it,
                      ),
                    )
                  }
                  placeholder="Há estacionamento no local?"
                  type="text"
                  value={item.pergunta}
                />
              </label>
              <label className={styles.field}>
                <span>Resposta</span>
                <textarea
                  onChange={(e) =>
                    setFaq((curr) =>
                      curr.map((it, idx) =>
                        idx === index ? { ...it, resposta: e.target.value } : it,
                      ),
                    )
                  }
                  placeholder="Sim, estacionamento coberto com acesso pela entrada B."
                  rows={2}
                  value={item.resposta}
                />
              </label>
              <Button
                onClick={() =>
                  setFaq((curr) => curr.filter((_, idx) => idx !== index))
                }
                type="button"
                variant="ghost"
              >
                <Trash2 aria-hidden="true" size={16} /> Remover
              </Button>
            </div>
          ))}
        </fieldset>

        <fieldset className={styles.section}>
          <div className={styles.sectionHeader}>
            <legend>Regras e acessibilidade</legend>
            <Button
              onClick={() => setRegras((current) => [...current, ''])}
              type="button"
              variant="secondary"
            >
              <Plus aria-hidden="true" size={16} /> Adicionar regra
            </Button>
          </div>
          {regras.map((regra, index) => (
            <div className={styles.inlineRow} key={index}>
              <input
                aria-label={`Regra ${index + 1}`}
                onChange={(e) =>
                  setRegras((curr) =>
                    curr.map((it, idx) => (idx === index ? e.target.value : it)),
                  )
                }
                placeholder="Ex: Classificação 18 anos / Acesso para cadeirantes"
                type="text"
                value={regra}
              />
              <Button
                onClick={() =>
                  setRegras((curr) => curr.filter((_, idx) => idx !== index))
                }
                type="button"
                variant="ghost"
              >
                <Trash2 aria-hidden="true" size={16} /> Remover
              </Button>
            </div>
          ))}
        </fieldset>

        <fieldset className={styles.section}>
          <div className={styles.sectionHeader}>
            <legend>Campos extras (chave-valor livre)</legend>
            <Button
              onClick={() =>
                setExtras((current) => [...current, { chave: '', valor: '' }])
              }
              type="button"
              variant="secondary"
            >
              <Plus aria-hidden="true" size={16} /> Adicionar campo
            </Button>
          </div>
          {extras.map((row, index) => (
            <div className={styles.rowCard} key={index}>
              <div className={styles.twoCols}>
                <label className={styles.field}>
                  <span>Campo</span>
                  <input
                    onChange={(e) =>
                      setExtras((curr) =>
                        curr.map((it, idx) =>
                          idx === index ? { ...it, chave: e.target.value } : it,
                        ),
                      )
                    }
                    placeholder="Ex: Dress code"
                    type="text"
                    value={row.chave}
                  />
                </label>
                <label className={styles.field}>
                  <span>Valor</span>
                  <input
                    onChange={(e) =>
                      setExtras((curr) =>
                        curr.map((it, idx) =>
                          idx === index ? { ...it, valor: e.target.value } : it,
                        ),
                      )
                    }
                    placeholder="Ex: Casual"
                    type="text"
                    value={row.valor}
                  />
                </label>
              </div>
              <Button
                onClick={() =>
                  setExtras((curr) => curr.filter((_, idx) => idx !== index))
                }
                type="button"
                variant="ghost"
              >
                <Trash2 aria-hidden="true" size={16} /> Remover
              </Button>
            </div>
          ))}
        </fieldset>

        <div className={styles.submitRow}>
          <Button isLoading={saveMutation.isPending} type="submit">
            <Save aria-hidden="true" size={18} />
            Salvar conteúdo
          </Button>
        </div>
      </form>
    </section>
  )
}
