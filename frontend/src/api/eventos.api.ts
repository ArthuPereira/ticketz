import type { ApiResponse } from '../types/api'
import type {
  Event,
  EventContent,
  EventContentPayload,
  EventCreatePayload,
  EventListParams,
  EventPage,
  EventUpdatePayload,
  TrendingEventsResponse,
} from '../types/events'
import { apiRequest } from './client'

export const EVENTS_PAGE_SIZE = 12
export const ORGANIZER_EVENTS_PAGE_SIZE = 20
export const TRENDING_EVENTS_LIMIT = 5

export function listEvents(
  { limit, offset }: EventListParams,
  signal?: AbortSignal,
): Promise<ApiResponse<EventPage>> {
  const searchParams = new URLSearchParams({
    limit: String(limit),
    offset: String(offset),
  })

  return apiRequest<EventPage>(`/eventos?${searchParams.toString()}`, { signal })
}

export async function listTrendingEvents(
  limit: number = TRENDING_EVENTS_LIMIT,
  signal?: AbortSignal,
): Promise<TrendingEventsResponse> {
  const searchParams = new URLSearchParams({ limit: String(limit) })
  const response = await apiRequest<TrendingEventsResponse>(
    `/eventos/em-alta?${searchParams.toString()}`,
    { signal },
  )

  return response.data
}

export function getEvent(
  eventId: number,
  signal?: AbortSignal,
): Promise<ApiResponse<Event>> {
  return apiRequest<Event>(`/eventos/${eventId}`, { signal })
}

export async function listOrganizerEvents(
  { limit, offset }: EventListParams,
  signal?: AbortSignal,
): Promise<EventPage> {
  const searchParams = new URLSearchParams({
    limit: String(limit),
    offset: String(offset),
  })
  const response = await apiRequest<EventPage>(
    `/eventos/meus?${searchParams.toString()}`,
    { signal },
  )

  return response.data
}

export async function createEvent(payload: EventCreatePayload): Promise<Event> {
  const response = await apiRequest<Event, EventCreatePayload>('/eventos', {
    body: payload,
    method: 'POST',
  })

  return response.data
}

export async function updateEvent(
  eventId: number,
  payload: EventUpdatePayload,
): Promise<Event> {
  const response = await apiRequest<Event, EventUpdatePayload>(
    `/eventos/${eventId}`,
    { body: payload, method: 'PUT' },
  )

  return response.data
}

export async function uploadEventBanner(
  eventId: number,
  file: File,
): Promise<Event> {
  const formData = new FormData()
  formData.append('arquivo', file)
  const response = await apiRequest<Event>(`/eventos/${eventId}/banner`, {
    body: formData,
    method: 'POST',
  })

  return response.data
}

export async function deactivateEvent(eventId: number): Promise<void> {
  await apiRequest(`/eventos/${eventId}`, { method: 'DELETE' })
}

export async function getEventContent(
  eventId: number,
  signal?: AbortSignal,
): Promise<EventContent> {
  const response = await apiRequest<EventContent>(`/eventos/${eventId}/conteudo`, {
    signal,
  })

  return response.data
}

export async function saveEventContent(
  eventId: number,
  payload: EventContentPayload,
): Promise<EventContent> {
  const response = await apiRequest<EventContent, EventContentPayload>(
    `/eventos/${eventId}/conteudo`,
    { body: payload, method: 'PUT' },
  )

  return response.data
}
