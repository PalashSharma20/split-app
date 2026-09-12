import client, { localClient } from './client'
import type { BalanceResult, BatchConfirmItem, BatchConfirmResponse, ConfirmRequest, ConfirmResponse, CustomExpenseRequest, EditTransactionRequest, RecurringExpense, RecurringExpenseRequest, SyncedPage, Transaction, UploadResult } from '../types'

export async function uploadCsv(file: File): Promise<UploadResult> {
  const form = new FormData()
  form.append('file', file)
  const res = await client.post<UploadResult>('/transactions/upload', form)
  return res.data
}

export async function listUnsynced(): Promise<Transaction[]> {
  const res = await client.get<Transaction[]>('/transactions/')
  return res.data
}

export async function confirmTransaction(
  id: number,
  body: ConfirmRequest,
): Promise<ConfirmResponse> {
  const res = await client.post<ConfirmResponse>(`/transactions/${id}/confirm`, body)
  return res.data
}

export async function batchConfirmTransactions(items: BatchConfirmItem[]): Promise<BatchConfirmResponse> {
  const res = await client.post<BatchConfirmResponse>('/transactions/batch-confirm', { items })
  return res.data
}

export async function clearPending(): Promise<void> {
  await client.delete('/transactions/pending')
}

export async function getLastTransactionDate(): Promise<{ date: string | null; fetch_start_date: string }> {
  const res = await client.get<{ date: string | null; fetch_start_date: string }>('/transactions/last-date')
  return res.data
}

export async function getSyncedTransactions(offset: number, limit = 25): Promise<SyncedPage> {
  const res = await client.get<SyncedPage>('/transactions/history', { params: { offset, limit } })
  return res.data
}

export async function getBalance(): Promise<BalanceResult> {
  const res = await client.get<BalanceResult>('/transactions/balance')
  return res.data
}

export async function createCustomExpense(body: CustomExpenseRequest): Promise<ConfirmResponse> {
  const res = await client.post<ConfirmResponse>('/transactions/custom', body)
  return res.data
}

export async function createRecurringExpense(body: RecurringExpenseRequest): Promise<void> {
  await client.post('/transactions/recurring', body)
}

export async function getRecurringExpenses(): Promise<RecurringExpense[]> {
  const res = await client.get<RecurringExpense[]>('/transactions/recurring')
  return res.data
}

export async function updateRecurringExpense(id: number, body: RecurringExpenseRequest): Promise<RecurringExpense> {
  const res = await client.patch<RecurringExpense>(`/transactions/recurring/${id}`, body)
  return res.data
}

export async function deleteRecurringExpense(id: number): Promise<void> {
  await client.delete(`/transactions/recurring/${id}`)
}

export async function editTransaction(id: number, body: EditTransactionRequest): Promise<ConfirmResponse> {
  const res = await client.patch<ConfirmResponse>(`/transactions/${id}`, body)
  return res.data
}

export async function deleteCustomExpense(id: number): Promise<void> {
  await client.delete(`/transactions/${id}/custom`)
}

export async function markSettled(): Promise<BalanceResult> {
  const res = await client.post<BalanceResult>('/transactions/settlements/mark-settled', {})
  return res.data
}


export async function fetchFromAmex(startDate: string): Promise<UploadResult> {
  // Step 1: pull raw CSV from AMEX via the local backend (reads Chrome cookies)
  const csvRes = await localClient.get<string>('/transactions/fetch-amex', {
    params: { start_date: startDate },
    responseType: 'text',
  })

  // Step 2: upload the CSV to the prod backend so it writes to the real DB
  const file = new File([csvRes.data], 'amex.csv', { type: 'text/csv' })
  return uploadCsv(file)
}
