import { Alert, Button, Group, Paper, Select, Stack, Text } from '@mantine/core'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { isAxiosError } from 'axios'
import { getAmexCardholders, mapPlaidCardholder, plaidSyncKey, syncAmexConnection } from '../api/plaid'
import type { PlaidStatus } from '../types'

export default function AmexPlaidConnection({ data, latestDate, syncDisabled, onReconnect }: {
  data: PlaidStatus
  latestDate?: string | null
  syncDisabled: boolean
  onReconnect?: () => void
}) {
  const queryClient = useQueryClient()
  const [message, setMessage] = useState<string | null>(null)
  const [showCardholders, setShowCardholders] = useState(false)
  const sync = useMutation({
    mutationKey: plaidSyncKey,
    mutationFn: () => syncAmexConnection(data, updated => queryClient.setQueryData(['plaid-status'], updated)),
    onSuccess: async result => {
      if (!result) {
        setMessage('AMEX cardholders need attention before transactions can be imported.')
        return
      }
      setMessage(result.inserted === 0 ? 'No new transactions.' : `${result.inserted} new transaction${result.inserted === 1 ? '' : 's'} imported.`)
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['pending'] }),
        queryClient.invalidateQueries({ queryKey: ['last-date'] }),
        queryClient.invalidateQueries({ queryKey: ['balance'] }),
      ])
    },
  })
  const mapCardholder = useMutation({
    mutationFn: ({ cardholderId, payer }: { cardholderId: number; payer: 'you' | 'other' }) => mapPlaidCardholder(cardholderId, payer),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['plaid-status'] }),
  })

  const holders = getAmexCardholders(data)
  const needsMapping = holders.some(holder => !holder.payer)
  const creditAccounts = data.accounts.filter(account => account.account_type === 'credit' && account.cardholders?.length)
  const busy = syncDisabled || mapCardholder.isPending || sync.isPending
  const error = sync.error || mapCardholder.error
  const detail = isAxiosError(error) ? error.response?.data?.detail : undefined
  return (
    <Paper withBorder radius="md" p="md">
      <Group justify="space-between" align="flex-start">
        <div>
          <Text fw={600}>American Express</Text>
          <Text size="xs" c="dimmed">{latestDate ? `Shared · Latest transaction: ${latestDate}` : 'Shared connection'}</Text>
        </div>
        <Group gap="xs">
          {holders.length > 0 && !needsMapping && <Button size="xs" variant="subtle" onClick={() => setShowCardholders(show => !show)}>{showCardholders ? 'Hide cardholders' : 'Cardholders'}</Button>}
          {onReconnect && <Button size="xs" variant="subtle" disabled={busy} onClick={onReconnect}>Reconnect</Button>}
          <Button size="xs" disabled={busy} loading={sync.isPending} onClick={() => sync.mutate()}>Sync</Button>
        </Group>
      </Group>
      {(showCardholders || needsMapping) && (
        <Stack gap="xs" mt="md">
          <Text size="sm" fw={600}>Assign AMEX cardholders</Text>
          {needsMapping && <Text size="xs" c="dimmed">Choose a person for each unassigned cardholder before importing.</Text>}
          {creditAccounts.map(account => (
            <Stack key={account.account_id} gap="xs">
              <Text size="sm">{account.official_name || account.name}{account.mask ? ` ····${account.mask}` : ''}</Text>
              {(account.cardholders ?? []).map(cardholder => (
                <Group key={cardholder.id} justify="space-between">
                  <Text size="sm">{cardholder.label}</Text>
                  <Select
                    w={180}
                    size="xs"
                    aria-label={`Assign ${cardholder.label}`}
                    placeholder="Choose person"
                    value={cardholder.payer}
                    allowDeselect={false}
                    disabled={busy}
                    data={[{ value: 'you', label: data.your_name }, { value: 'other', label: data.other_name }]}
                    onChange={payer => {
                      if (payer === 'you' || payer === 'other') {
                        sync.reset()
                        mapCardholder.mutate({ cardholderId: cardholder.id, payer })
                      }
                    }}
                  />
                </Group>
              ))}
            </Stack>
          ))}
        </Stack>
      )}
      {error ? <Alert color="red" mt="md">{typeof detail === 'string' ? detail : typeof detail?.message === 'string' ? detail.message : error.message}</Alert> :
        message && <Alert color="blue" mt="md">{message}</Alert>}
    </Paper>
  )
}
