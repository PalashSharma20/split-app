import client from './client'
import type { AdditionalPlaidCardBank, PlaidCardholder, PlaidStatus, PlaidSyncResult } from '../types'

export interface PlaidCardConnection {
  id: number
  bank: AdditionalPlaidCardBank
  owner_name: string
  mine: boolean
  import_from: string | null
  has_synced: boolean
  accounts: Array<{ id: number; name: string; mask: string | null; selected: boolean }>
}

export async function getPlaidStatus(): Promise<PlaidStatus> {
  const res = await client.get<PlaidStatus>('/plaid/status')
  return res.data
}

export async function createPlaidLinkToken(): Promise<string> {
  const res = await client.post<{ link_token: string }>('/plaid/link-token')
  return res.data.link_token
}

export async function exchangePlaidToken(publicToken: string): Promise<PlaidStatus> {
  const res = await client.post<PlaidStatus>('/plaid/exchange', { public_token: publicToken })
  return res.data
}

export async function discoverPlaidCardholders(): Promise<PlaidStatus> {
  const res = await client.post<PlaidStatus>('/plaid/cardholders/discover')
  return res.data
}

export async function mapPlaidCardholder(cardholderId: number, payer: 'you' | 'other'): Promise<PlaidCardholder> {
  const res = await client.patch<PlaidCardholder>(`/plaid/cardholders/${cardholderId}/payer`, { payer })
  return res.data
}

export async function syncPlaidTransactions(): Promise<PlaidSyncResult> {
  const res = await client.post<PlaidSyncResult>('/plaid/sync')
  return res.data
}

export async function listCardConnections(): Promise<PlaidCardConnection[]> {
  return (await client.get<PlaidCardConnection[]>('/plaid/cards')).data
}

export async function createCardLinkToken(bank: AdditionalPlaidCardBank): Promise<string> {
  return (await client.post<{ link_token: string }>('/plaid/cards/link-token', null, { params: { bank } })).data.link_token
}

export async function exchangeCardLinkToken(bank: AdditionalPlaidCardBank, publicToken: string) {
  await client.post('/plaid/cards/exchange', { bank, public_token: publicToken })
}

export async function configureCardConnection(id: number, importFrom: string, accountIds: number[]) {
  await client.patch(`/plaid/cards/${id}`, { import_from: importFrom, account_ids: accountIds })
}

export async function refreshCardLinkToken(id: number): Promise<string> {
  return (await client.post<{ link_token: string }>(`/plaid/cards/${id}/reconnect`)).data.link_token
}

export async function syncCardConnection(id: number): Promise<PlaidSyncResult> {
  return (await client.post<PlaidSyncResult>(`/plaid/cards/${id}/sync`)).data
}
