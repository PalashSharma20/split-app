import { Alert, Badge, Button, Group, Paper, Select, Stack, Text } from '@mantine/core'
import { IconLink, IconRefresh } from '@tabler/icons-react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { isAxiosError } from 'axios'
import { usePlaidLink } from 'react-plaid-link'
import { createPlaidLinkToken, discoverPlaidCardholders, exchangePlaidToken, getPlaidStatus, mapPlaidCardholder, syncPlaidTransactions } from '../api/plaid'
import type { PlaidStatus } from '../types'

const TOKEN_KEY = 'split-plaid-link-token'

function getCardholders(status: PlaidStatus) {
  return status.accounts.filter(account => account.account_type === 'credit').flatMap(account => account.cardholders ?? [])
}

function needsAssignment(error: unknown) {
  if (!isAxiosError(error) || error.response?.status !== 409) return false
  const detail = error.response.data?.detail
  return detail?.code === 'CARDHOLDER_ASSIGNMENT_REQUIRED' ||
    (typeof detail === 'string' && detail.startsWith('An AMEX cardholder needs an assignment.'))
}

export default function PlaidImport({ onImport }: { onImport: () => void }) {
  const queryClient = useQueryClient()
  const status = useQuery({ queryKey: ['plaid-status'], queryFn: getPlaidStatus })
  const [linkToken, setLinkToken] = useState<string | null>(() => {
    return window.location.search.includes('oauth_state_id') ? localStorage.getItem(TOKEN_KEY) : null
  })
  const [message, setMessage] = useState<string | null>(null)
  const [showCardholders, setShowCardholders] = useState(false)
  const discover = useMutation({
    mutationFn: discoverPlaidCardholders,
    onSuccess: result => {
      queryClient.setQueryData(['plaid-status'], result)
      setMessage(getCardholders(result).length ? null : 'Plaid hasn’t returned any cardholders yet. Try Sync again shortly.')
    },
  })
  const exchange = useMutation({
    mutationFn: exchangePlaidToken,
    onSuccess: result => {
      localStorage.removeItem(TOKEN_KEY)
      setLinkToken(null)
      queryClient.setQueryData(['plaid-status'], result)
      discover.mutate()
    },
  })
  const link = usePlaidLink({
    token: linkToken,
    onSuccess: publicToken => exchange.mutate(publicToken),
    receivedRedirectUri: window.location.search.includes('oauth_state_id') ? window.location.href : undefined,
  })
  useEffect(() => { if (linkToken && link.ready) link.open() }, [linkToken, link.ready, link.open])

  const connect = useMutation({
    mutationFn: createPlaidLinkToken,
    onSuccess: token => { localStorage.setItem(TOKEN_KEY, token); setLinkToken(token) },
  })
  const sync = useMutation({
    mutationFn: async (hasCardholders: boolean) => {
      if (hasCardholders) {
        try {
          return await syncPlaidTransactions()
        } catch (error) {
          if (!needsAssignment(error)) throw error
        }
      }
      const updated = await discover.mutateAsync()
      const holders = getCardholders(updated)
      if (!holders.length || holders.some(holder => !holder.payer)) return null
      return syncPlaidTransactions()
    },
    onSuccess: async result => {
      if (!result) return
      if (result.inserted > 0) onImport()
      setMessage(result.inserted === 0 ? 'No new transactions.' : `${result.inserted} new transaction${result.inserted === 1 ? '' : 's'} imported.`)
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['pending'] }),
        queryClient.invalidateQueries({ queryKey: ['last-date'] }),
      ])
    },
  })
  const mapCardholder = useMutation({
    mutationFn: ({ cardholderId, payer }: { cardholderId: number; payer: 'you' | 'other' }) => mapPlaidCardholder(cardholderId, payer),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['plaid-status'] }),
  })

  if (status.isLoading) return <Text size="sm" c="dimmed" mt="md">Checking Plaid connection…</Text>
  if (status.isError) return <Alert color="red" mt="md">Couldn’t check the Plaid connection. <Button variant="subtle" size="compact-sm" onClick={() => status.refetch()}>Retry</Button></Alert>
  if (!status.data?.configured) return <Alert color="orange" mt="md">Plaid isn’t configured on the backend.</Alert>
  const data = status.data
  const holders = getCardholders(data)
  const needsMapping = holders.some(holder => !holder.payer)
  const creditAccounts = data.accounts.filter(account => account.account_type === 'credit' && account.cardholders?.length)
  const busy = discover.isPending || mapCardholder.isPending || sync.isPending
  const error = sync.error || mapCardholder.error || discover.error || exchange.error || connect.error
  const detail = isAxiosError(error) ? error.response?.data?.detail : undefined
  return (
    <Paper withBorder radius="md" p="md" mt="md">
      <Group justify="space-between" align="flex-start">
        <div>
          <Group gap="xs"><Text fw={700}>Plaid connection</Text><Badge variant="light" color={data.connected ? 'green' : 'gray'}>{data.connected ? 'Connected' : data.environment}</Badge></Group>
          <Text size="xs" c="dimmed">Secure AMEX OAuth and incremental transaction sync</Text>
        </div>
        <Group gap="xs">
          {!data.connected && <Button variant="default" leftSection={<IconLink size={16} />} loading={connect.isPending || exchange.isPending} onClick={() => connect.mutate()}>Connect AMEX</Button>}
          {data.connected && <>
            {holders.length > 0 && !needsMapping && <Button variant="subtle" onClick={() => setShowCardholders(show => !show)}>{showCardholders ? 'Hide cardholders' : 'Cardholders'}</Button>}
            <Button leftSection={<IconRefresh size={16} />} disabled={busy} loading={sync.isPending || discover.isPending} onClick={() => {
              discover.reset()
              sync.mutate(holders.length > 0 && !needsMapping)
            }}>Sync</Button>
          </>}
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
