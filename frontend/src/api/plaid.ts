import client from './client'
import type { PlaidCardholder, PlaidStatus, PlaidSyncResult } from '../types'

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
