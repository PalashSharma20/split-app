import client from './client'

export interface AppleCardOwner {
  id: number
  name: string
  latest_cleared_on: string | null
}

export interface AppleCardRow {
  date: string
  cleared_on: string
  description: string
  merchant: string
  amount: string
}

export async function getAppleCardOwners(): Promise<AppleCardOwner[]> {
  return (await client.get('/transactions/apple-card/status')).data
}

export async function importAppleCard(body: { owner_id: number; purchased_by: string | null; rows: AppleCardRow[] }): Promise<{
  inserted: number
  duplicates: number
}> {
  return (await client.post('/transactions/apple-card/import', body)).data
}
