import type { AdditionalPlaidCardBank, TransactionSource } from '../types'

export const additionalPlaidCardBanks: Record<AdditionalPlaidCardBank, string> = {
  bofa: 'Bank of America',
  wells_fargo: 'Wells Fargo',
  capital_one: 'Capital One',
  discover: 'Discover',
}

export const sourceLabels: Record<TransactionSource, string> = {
  ...additionalPlaidCardBanks,
  amex: 'AMEX',
  apple_card: 'Apple Card',
  custom: 'Custom',
  recurring: 'Recurring',
}
