import { Alert, Badge, Button, Group, Paper, Select, Stack, Text } from '@mantine/core'
import { IconLink, IconRefresh } from '@tabler/icons-react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { isAxiosError } from 'axios'
import { usePlaidLink } from 'react-plaid-link'
import { createPlaidLinkToken, discoverPlaidCardholders, exchangePlaidToken, getPlaidStatus, mapPlaidCardholder, syncPlaidTransactions } from '../api/plaid'

const TOKEN_KEY = 'split-plaid-link-token'

export default function PlaidImport() {
  const queryClient = useQueryClient()
  const status = useQuery({ queryKey: ['plaid-status'], queryFn: getPlaidStatus })
  const [linkToken, setLinkToken] = useState<string | null>(() => {
    return window.location.search.includes('oauth_state_id') ? localStorage.getItem(TOKEN_KEY) : null
  })
  const [message, setMessage] = useState<string | null>(null)
  const exchange = useMutation({
    mutationFn: exchangePlaidToken,
    onSuccess: async () => {
      localStorage.removeItem(TOKEN_KEY)
      setLinkToken(null)
      setMessage('AMEX connected. Find and assign cardholders before syncing.')
      await queryClient.invalidateQueries({ queryKey: ['plaid-status'] })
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
    mutationFn: syncPlaidTransactions,
    onSuccess: async result => {
      setMessage(`${result.inserted} new transaction${result.inserted === 1 ? '' : 's'} imported.`)
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['pending'] }),
        queryClient.invalidateQueries({ queryKey: ['last-date'] }),
      ])
    },
  })
  const discover = useMutation({
    mutationFn: discoverPlaidCardholders,
    onSuccess: result => {
      queryClient.setQueryData(['plaid-status'], result)
      const hasCardholders = result.accounts.some(account => account.cardholders.length > 0)
      setMessage(hasCardholders ? null : 'Plaid hasn’t returned any cardholders yet. Try again shortly or use the AMEX CSV.')
    },
  })
  const mapCardholder = useMutation({
    mutationFn: ({ cardholderId, payer }: { cardholderId: number; payer: 'you' | 'other' }) => mapPlaidCardholder(cardholderId, payer),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['plaid-status'] }),
  })

  if (status.isLoading || !status.data?.configured) return null
  const data = status.data
  const creditAccounts = data.accounts.filter(account => account.account_type === 'credit')
  const readyToSync = creditAccounts.length > 0 && creditAccounts.every(
    account => account.cardholders?.length > 0 && account.cardholders.every(cardholder => cardholder.payer),
  )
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
            <Button variant="default" disabled={busy} loading={discover.isPending} onClick={() => { sync.reset(); discover.mutate() }}>Find cardholders</Button>
            <Button leftSection={<IconRefresh size={16} />} disabled={!readyToSync || busy} loading={sync.isPending} onClick={() => sync.mutate()}>Sync</Button>
          </>}
        </Group>
      </Group>
      {creditAccounts.length > 0 && (
        <Stack gap="xs" mt="md">
          <Text size="sm" fw={600}>Assign AMEX cardholders</Text>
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
      {error ? <Alert color="red" mt="md">{typeof detail === 'string' ? detail : error.message}</Alert> :
        message && <Alert color="blue" mt="md">{message}</Alert>}
    </Paper>
  )
}
