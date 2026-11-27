import Papa from 'papaparse'
import type { AppleCardRow } from '../api/appleCard'

const requiredFields = ['Transaction Date', 'Clearing Date', 'Description', 'Merchant', 'Type', 'Amount (USD)']

function isoDate(value: string) {
  const match = /^(\d{1,2})\/(\d{1,2})\/(\d{4})$/.exec(value)
  if (!match) throw new Error('Use dates in the Apple Wallet export format (MM/DD/YYYY).')
  const iso = `${match[3]}-${match[1].padStart(2, '0')}-${match[2].padStart(2, '0')}`
  const parsed = new Date(`${iso}T00:00:00Z`)
  if (Number.isNaN(parsed.valueOf()) || parsed.toISOString().slice(0, 10) !== iso) {
    throw new Error('The file contains an invalid date.')
  }
  return iso
}

export function parseAppleCardCsv(csv: string) {
  const parsed = Papa.parse<Record<string, string>>(csv, { header: true, skipEmptyLines: 'greedy' })
  if (parsed.errors.length || !requiredFields.every(field => parsed.meta.fields?.includes(field))) {
    throw new Error('Choose an unmodified Apple Card transactions CSV from Wallet.')
  }
  if (parsed.data.length > 1000) throw new Error('Export a shorter date range (up to 1,000 rows per file).')

  const rows: AppleCardRow[] = []
  const names = new Map<string, string>()
  let skipped = 0
  for (const row of parsed.data) {
    const type = row.Type.trim().toLowerCase()
    if (!['purchase', 'return', 'refund'].includes(type)) {
      skipped++
      continue
    }
    const amount = row['Amount (USD)'].trim()
    if (!/^-?\d{1,8}(\.\d{1,2})?$/.test(amount) || Number(amount) === 0) {
      throw new Error('The file contains an invalid purchase or refund amount.')
    }
    const description = row.Description.trim() || row.Merchant.trim()
    const merchant = row.Merchant.trim() || description
    if (!description || description.length > 255 || merchant.length > 255) {
      throw new Error('The file contains a missing or unusually long merchant description.')
    }
    const purchasedBy = row['Purchased By']?.trim().replace(/\s+/g, ' ')
    if (purchasedBy) names.set(purchasedBy.toLowerCase(), purchasedBy)
    const magnitude = amount.replace(/^-/, '')
    rows.push({
      date: isoDate(row['Transaction Date'].trim()),
      cleared_on: isoDate(row['Clearing Date'].trim()),
      description, merchant,
      amount: type === 'purchase' ? magnitude : `-${magnitude}`,
    })
  }
  if (names.size > 1) throw new Error('This export contains more than one cardholder. Export each card separately.')
  return { rows, purchasedBy: [...names.values()][0] ?? null, skipped }
}
