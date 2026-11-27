import { Alert, Badge, Button, Group, Paper, Select, Stack, Text } from '@mantine/core'
import { IconLink, IconRefresh } from '@tabler/icons-react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { usePlaidLink } from 'react-plaid-link'
import { createPlaidLinkToken, exchangePlaidToken, getPlaidStatus, mapPlaidAccount, syncPlaidTransactions } from '../api/plaid'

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
      setMessage('AMEX connected. Assign each card before syncing.')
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
  const mapAccount = useMutation({
    mutationFn: ({ accountId, payer }: { accountId: string; payer: 'you' | 'other' }) => mapPlaidAccount(accountId, payer),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['plaid-status'] }),
  })

  if (status.isLoading || !status.data?.configured) return null
  const data = status.data
  const creditAccounts = data.accounts.filter(account => account.account_type === 'credit')
  return (
    <Paper withBorder radius="md" p="md" mt="md">
      <Group justify="space-between" align="flex-start">
        <div>
          <Group gap="xs"><Text fw={700}>Plaid connection</Text><Badge variant="light" color={data.connected ? 'green' : 'gray'}>{data.connected ? 'Connected' : data.environment}</Badge></Group>
          <Text size="xs" c="dimmed">Secure AMEX OAuth and incremental transaction sync</Text>
        </div>
        <Group gap="xs">
          <Button variant="default" leftSection={<IconLink size={16} />} loading={connect.isPending || exchange.isPending} onClick={() => connect.mutate()}>{data.connected ? 'Reconnect' : 'Connect AMEX'}</Button>
          {data.connected && <Button leftSection={<IconRefresh size={16} />} loading={sync.isPending} onClick={() => sync.mutate()}>Sync</Button>}
        </Group>
      </Group>
      {creditAccounts.length > 0 && (
        <Stack gap="xs" mt="md">
          <Text size="sm" fw={600}>Assign AMEX cards</Text>
          {creditAccounts.map(account => (
            <Group key={account.account_id} justify="space-between" wrap="nowrap">
              <Text size="sm">{account.official_name || account.name}{account.mask ? ` ····${account.mask}` : ''}</Text>
              <Select
                w={180}
                size="xs"
                placeholder="Choose card member"
                value={account.payer}
                allowDeselect={false}
                data={[{ value: 'you', label: data.your_name }, { value: 'other', label: data.other_name }]}
                onChange={payer => payer && mapAccount.mutate({ accountId: account.account_id, payer: payer as 'you' | 'other' })}
              />
            </Group>
          ))}
        </Stack>
      )}
      {message && <Alert color="green" mt="md">{message}</Alert>}
      {(connect.error || exchange.error || sync.error || mapAccount.error) && <Alert color="red" mt="md">{String((connect.error || exchange.error || sync.error || mapAccount.error) instanceof Error ? (connect.error || exchange.error || sync.error || mapAccount.error)?.message : 'Plaid request failed')}</Alert>}
    </Paper>
  )
}
