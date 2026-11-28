import { useIsMutating, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { isAxiosError } from 'axios'
import { getPlaidStatus, listCardConnections, plaidSyncKey, syncAmexConnection, syncCardConnection } from '../api/plaid'
import { additionalPlaidCardBanks } from '../utils/transactionSources'

export function plaidErrorText(error: unknown) {
  const detail = isAxiosError(error) ? error.response?.data?.detail : undefined
  if (typeof detail === 'string') return detail
  if (typeof detail?.message === 'string') return detail.message
  return error instanceof Error ? error.message : 'Sync could not be completed.'
}

export function usePlaidSync() {
  const queryClient = useQueryClient()
  const connections = useQuery({ queryKey: ['plaid-cards'], queryFn: listCardConnections })
  const plaidStatus = useQuery({ queryKey: ['plaid-status'], queryFn: getPlaidStatus })
  const loading = connections.isLoading || plaidStatus.isLoading
  const loadFailed = connections.isError || plaidStatus.isError
  const hasReadyConnection = Boolean(plaidStatus.data?.connected || connections.data?.some(card => card.import_from))
  const syncing = useIsMutating({ mutationKey: plaidSyncKey }) > 0
  const syncAll = useMutation({
    mutationKey: plaidSyncKey,
    mutationFn: async () => {
      const status = plaidStatus.data
      const cards = connections.data ?? []
      const jobs = cards.filter(card => card.import_from).map(card => ({
        label: `${additionalPlaidCardBanks[card.bank]} · ${card.owner_name}`,
        sync: () => syncCardConnection(card.id),
      }))
      if (status?.connected) {
        jobs.unshift({
          label: 'American Express',
          sync: async () => {
            const result = await syncAmexConnection(status, updated => queryClient.setQueryData(['plaid-status'], updated))
            if (!result) throw new Error('Check the AMEX cardholder assignments before syncing again.')
            return result
          },
        })
      }
      const results = await Promise.allSettled(jobs.map(job => job.sync()))
      const issues = cards.filter(card => !card.import_from).map(card =>
        `${additionalPlaidCardBanks[card.bank]} · ${card.owner_name}: finish card setup first.`,
      )
      let inserted = 0
      let succeeded = 0
      results.forEach((result, index) => {
        if (result.status === 'fulfilled') {
          inserted += result.value.inserted
          succeeded++
        } else {
          issues.push(`${jobs[index].label}: ${plaidErrorText(result.reason)}`)
        }
      })
      return { inserted, issues, attempted: results.length, succeeded }
    },
    onSuccess: async () => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['plaid-cards'] }),
        queryClient.invalidateQueries({ queryKey: ['pending'] }),
        queryClient.invalidateQueries({ queryKey: ['last-date'] }),
        queryClient.invalidateQueries({ queryKey: ['balance'] }),
      ])
    },
  })
  return { connections, plaidStatus, loading, loadFailed, hasReadyConnection, syncing, syncAll }
}
