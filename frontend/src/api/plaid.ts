import client from './client'
import type { PlaidAccount, PlaidStatus, PlaidSyncResult } from '../types'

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

export async function mapPlaidAccount(accountId: string, payer: 'you' | 'other'): Promise<PlaidAccount> {
  const res = await client.patch<PlaidAccount>(`/plaid/accounts/${accountId}/payer`, { payer })
  return res.data
}

export async function syncPlaidTransactions(): Promise<PlaidSyncResult> {
  const res = await client.post<PlaidSyncResult>('/plaid/sync')
  return res.data
}
