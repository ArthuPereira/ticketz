export interface ApiResponse<T> {
  data: T
  status: number
}

export interface ApiErrorData {
  status: number
  detail: unknown
  retryAfter?: number
}

export interface ApiValidationIssue {
  loc?: Array<number | string>
  msg?: string
  type?: string
}

export type ApiFieldErrors = Record<string, string>
