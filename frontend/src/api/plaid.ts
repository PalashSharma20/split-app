import client from './client'
import { isAxiosError } from 'axios'
import type { AdditionalPlaidCardBank, PlaidCardBank, PlaidCardholder, PlaidStatus, PlaidSyncResult } from '../types'

export const plaidSyncKey = ['plaid-sync']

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

export function getAmexCardholders(status: PlaidStatus) {
  return status.accounts.filter(account => account.account_type === 'credit').flatMap(account => account.cardholders ?? [])
}

export async function syncAmexConnection(
  status: PlaidStatus, onDiscovered: (status: PlaidStatus) => void,
): Promise<PlaidSyncResult | null> {
  const holders = getAmexCardholders(status)
  if (holders.length && holders.every(holder => holder.payer)) {
    try {
      return await syncPlaidTransactions()
    } catch (error) {
      const detail = isAxiosError(error) && error.response?.status === 409 ? error.response.data?.detail : undefined
      if (detail?.code !== 'CARDHOLDER_ASSIGNMENT_REQUIRED' &&
          !(typeof detail === 'string' && detail.startsWith('An AMEX cardholder needs an assignment.'))) {
        throw error
      }
    }
  }
  const updated = await discoverPlaidCardholders()
  onDiscovered(updated)
  const discovered = getAmexCardholders(updated)
  if (!discovered.length || discovered.some(holder => !holder.payer)) return null
  return syncPlaidTransactions()
}

export async function listCardConnections(): Promise<PlaidCardConnection[]> {
  return (await client.get<PlaidCardConnection[]>('/plaid/cards')).data
}

export async function createCardLinkToken(): Promise<string> {
  return (await client.post<{ link_token: string }>('/plaid/cards/link-token')).data.link_token
}

export async function exchangeCardLinkToken(publicToken: string, institutionName?: string) {
  const res = await client.post<{ bank: PlaidCardBank }>('/plaid/cards/exchange', {
    public_token: publicToken, institution_name: institutionName,
  })
  return res.data.bank
}

export async function configureCardConnection(id: number, importFrom: string, accountIds: number[]) {
  await client.patch(`/plaid/cards/${id}`, { import_from: importFrom, account_ids: accountIds })
}

export async function refreshCardLinkToken(id: number | 'amex'): Promise<string> {
  const endpoint = id === 'amex' ? '/plaid/amex/reconnect' : `/plaid/cards/${id}/reconnect`
  return (await client.post<{ link_token: string }>(endpoint)).data.link_token
}

export async function syncCardConnection(id: number): Promise<PlaidSyncResult> {
  return (await client.post<PlaidSyncResult>(`/plaid/cards/${id}/sync`)).data
}
