import { Alert, Button, Card, Checkbox, Group, Paper, Select, Stack, Text, TextInput } from '@mantine/core'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { isAxiosError } from 'axios'
import { useEffect, useState } from 'react'
import { usePlaidLink } from 'react-plaid-link'
import {
  configureCardConnection, createCardLinkToken, createPlaidLinkToken, exchangeCardLinkToken, exchangePlaidToken,
  getPlaidStatus, listCardConnections, refreshCardLinkToken, syncCardConnection, type PlaidCardConnection,
} from '../api/plaid'
import type { PlaidCardBank } from '../types'
import { additionalPlaidCardBanks } from '../utils/transactionSources'
import AmexPlaidConnection from './AmexPlaidConnection'

type LinkAction = { bank: PlaidCardBank } | { connectionId: number }
type LinkState = LinkAction & { token: string }
const LINK_KEY = 'split-plaid-card-link'
const LEGACY_AMEX_KEY = 'split-plaid-link-token'
const banks = { amex: 'American Express', ...additionalPlaidCardBanks }

function readLinkState(): LinkState | null {
  if (!new URLSearchParams(window.location.search).has('oauth_state_id')) return null
  try {
    const state = JSON.parse(localStorage.getItem(LINK_KEY) ?? 'null')
    if (typeof state?.token === 'string') return state
    const token = localStorage.getItem(LEGACY_AMEX_KEY)
    return token ? { bank: 'amex', token } : null
  } catch {
    return null
  }
}

function errorText(error: Error) {
  const detail = isAxiosError(error) ? error.response?.data?.detail : undefined
  return typeof detail === 'string' ? detail : error.message
}

export default function PlaidConnections({ onImport, latestAmexDate }: {
  onImport: () => void
  latestAmexDate?: string | null
}) {
  const queryClient = useQueryClient()
  const connections = useQuery({ queryKey: ['plaid-cards'], queryFn: listCardConnections })
  const plaidStatus = useQuery({ queryKey: ['plaid-status'], queryFn: getPlaidStatus })
  const canLink = Boolean(plaidStatus.data?.configured && plaidStatus.data.can_link !== false)
  const [bank, setBank] = useState<PlaidCardBank | null>(null)
  const [linkState, setLinkState] = useState<LinkState | null>(readLinkState)
  const [linkMessage, setLinkMessage] = useState<string | null>(null)

  function clearLink() {
    localStorage.removeItem(LINK_KEY)
    localStorage.removeItem(LEGACY_AMEX_KEY)
    setLinkState(null)
    const url = new URL(window.location.href)
    if (url.searchParams.has('oauth_state_id')) {
      url.searchParams.delete('oauth_state_id')
      window.history.replaceState(window.history.state, '', url)
    }
  }

  const exchange = useMutation({
    mutationFn: async ({ bank, token }: { bank: PlaidCardBank; token: string }) => {
      if (bank === 'amex') {
        queryClient.setQueryData(['plaid-status'], await exchangePlaidToken(token))
      } else {
        await exchangeCardLinkToken(bank, token)
        await queryClient.invalidateQueries({ queryKey: ['plaid-cards'] })
      }
      return bank
    },
    onSuccess: bank => {
      setBank(null)
      setLinkMessage(bank === 'amex' ? 'Connected. Use Sync to import transactions.' : 'Connected. Choose cards and a start date before syncing.')
    },
  })
  const startLink = useMutation({
    mutationFn: async (action: LinkAction) => {
      const token = 'connectionId' in action ? await refreshCardLinkToken(action.connectionId)
        : action.bank === 'amex' ? await createPlaidLinkToken()
        : await createCardLinkToken(action.bank)
      return { ...action, token }
    },
    onSuccess: state => {
      localStorage.removeItem(LEGACY_AMEX_KEY)
      localStorage.setItem(LINK_KEY, JSON.stringify(state))
      setLinkState(state)
    },
  })
  const link = usePlaidLink({
    token: linkState?.token ?? null,
    receivedRedirectUri: new URLSearchParams(window.location.search).has('oauth_state_id') ? window.location.href : undefined,
    onSuccess: publicToken => {
      if (linkState && 'bank' in linkState && publicToken) exchange.mutate({ bank: linkState.bank, token: publicToken })
      else if (linkState && 'connectionId' in linkState) setLinkMessage('Reconnected. Use Sync to import new purchases.')
      clearLink()
    },
    onExit: error => {
      if (error) setLinkMessage(error.display_message || 'Plaid Link closed with an error. Try again.')
      clearLink()
    },
  })
  useEffect(() => { if (linkState && link.ready) link.open() }, [linkState, link.ready, link.open])

  const options = Object.entries(banks)
    .filter(([value]) => value === 'amex'
      ? !plaidStatus.data?.connected
      : !connections.data?.some(connection => connection.mine && connection.bank === value))
    .map(([value, label]) => ({ value, label }))
  const linkBusy = startLink.isPending || exchange.isPending || linkState !== null
  const linkError = startLink.error || exchange.error

  function openLink(action: LinkAction) {
    exchange.reset()
    setLinkMessage(null)
    startLink.mutate(action)
  }

  return (
    <Card withBorder radius="lg" p="lg">
      <Stack gap="sm">
        <div>
          <Text fw={700}>Plaid connections</Text>
          <Text size="sm" c="dimmed">Both users can sync connected cards. Sign in as the card owner to add or reconnect a bank.</Text>
        </div>
        {(connections.isLoading || plaidStatus.isLoading) && <Text size="sm" c="dimmed">Checking connections…</Text>}
        {plaidStatus.isError && <Alert color="red">Couldn’t check Plaid status. <Button size="compact-sm" variant="subtle" onClick={() => plaidStatus.refetch()}>Retry</Button></Alert>}
        {connections.isError && <Alert color="red">Couldn’t load card connections. <Button size="compact-sm" variant="subtle" onClick={() => connections.refetch()}>Retry</Button></Alert>}
        {plaidStatus.data?.configured === false && <Alert color="orange">Plaid isn’t configured on the backend.</Alert>}
        {plaidStatus.data?.can_link === false && <Text size="xs" c="dimmed">Local test mode: sync existing connections.</Text>}
        {plaidStatus.data?.connected && <AmexPlaidConnection data={plaidStatus.data} latestDate={latestAmexDate} onImport={onImport} />}
        {connections.data?.map(connection => (
          <ConnectedCard key={connection.id} connection={connection} onImport={onImport} canLink={canLink}
            reconnectDisabled={linkBusy} onReconnect={() => openLink({ connectionId: connection.id })} />
        ))}
        {canLink && connections.data && options.length > 0 && (
          <Stack gap="xs">
            <Group align="end">
              <Select label="Bank" placeholder="Choose a bank" value={bank} onChange={value => setBank(value as PlaidCardBank | null)} data={options} disabled={linkBusy} />
              <Button variant="default" disabled={!bank || linkBusy} onClick={() => {
                if (bank) openLink({ bank })
              }}>Add bank</Button>
            </Group>
            {bank && <Text size="xs" c="dimmed">Choose {banks[bank]} and select only the credit cards you want to share in Plaid Link.</Text>}
          </Stack>
        )}
        {linkError ? <Alert color="red">{errorText(linkError)}</Alert> : linkMessage && <Alert color="blue">{linkMessage}</Alert>}
      </Stack>
    </Card>
  )
}

function ConnectedCard({ connection, onImport, onReconnect, reconnectDisabled, canLink }: {
  connection: PlaidCardConnection
  onImport: () => void
  onReconnect: () => void
  reconnectDisabled: boolean
  canLink: boolean
}) {
  const queryClient = useQueryClient()
  const [start, setStart] = useState(connection.import_from ?? '')
  const [selected, setSelected] = useState(connection.accounts.filter(account => account.selected).map(account => String(account.id)))
  const [editing, setEditing] = useState(connection.mine && !connection.import_from)
  const [message, setMessage] = useState<string | null>(null)
  const setup = useMutation({
    mutationFn: () => configureCardConnection(connection.id, start, selected.map(Number)),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ['plaid-cards'] })
      setEditing(false)
    },
  })
  const sync = useMutation({
    mutationFn: () => syncCardConnection(connection.id),
    onSuccess: async result => {
      if (result.inserted) onImport()
      setMessage(result.inserted ? `${result.inserted} new purchases and refunds queued for review.` : 'No new purchases or refunds.')
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['plaid-cards'] }),
        queryClient.invalidateQueries({ queryKey: ['pending'] }),
      ])
    },
  })
  const error = setup.error || sync.error
  const accounts = editing ? connection.accounts : connection.accounts.filter(account => account.selected)

  return (
    <Paper withBorder p="md" radius="md">
      <Stack gap="xs">
        <Group justify="space-between">
          <div><Text fw={600}>{additionalPlaidCardBanks[connection.bank]}</Text><Text size="xs" c="dimmed">{connection.owner_name}</Text></div>
          <Group gap="xs">
            {canLink && connection.mine && <Button size="xs" variant="subtle" disabled={reconnectDisabled || sync.isPending || setup.isPending} onClick={onReconnect}>Reconnect</Button>}
            {!editing && connection.import_from && <Button size="xs" loading={sync.isPending} disabled={reconnectDisabled} onClick={() => sync.mutate()}>Sync</Button>}
          </Group>
        </Group>
        {editing ? <>
          <Checkbox.Group label="Cards to import" value={selected} onChange={setSelected}>
            <Stack gap="xs" mt="xs">
              {accounts.map(account => <Checkbox key={account.id} value={String(account.id)}
                label={`${account.name}${account.mask ? ` ····${account.mask}` : ''}`} />)}
            </Stack>
          </Checkbox.Group>
          <TextInput label="Start date" description="Choose the first transaction date you haven’t already recorded." type="date"
            value={start} onChange={event => setStart(event.currentTarget.value)} />
          <Button w="fit-content" variant="light" disabled={!start || !selected.length || reconnectDisabled} loading={setup.isPending}
            onClick={() => setup.mutate()}>Save card setup</Button>
        </> : <>
          <Text size="sm" c="dimmed">{connection.import_from ? `Imports purchases dated ${connection.import_from} or later.` : 'Waiting for the owner to finish setup.'}</Text>
          {accounts.map(account => <Text key={account.id} size="sm">{account.name}{account.mask ? ` ····${account.mask}` : ''}</Text>)}
          {connection.mine && !connection.has_synced && <Button w="fit-content" size="xs" variant="subtle" disabled={sync.isPending} onClick={() => setEditing(true)}>Edit setup</Button>}
        </>}
        {error ? <Alert color="red">{errorText(error)}</Alert> : message && <Alert color="blue">{message}</Alert>}
      </Stack>
    </Paper>
  )
}
