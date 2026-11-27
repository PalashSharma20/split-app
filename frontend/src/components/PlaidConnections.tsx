import { Alert, Button, Card, Checkbox, Group, Paper, Stack, Text, TextInput } from '@mantine/core'
import { useIsMutating, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { isAxiosError } from 'axios'
import { useEffect, useRef, useState } from 'react'
import { usePlaidLink } from 'react-plaid-link'
import { useLocation, useNavigate } from 'react-router-dom'
import {
  configureCardConnection, createCardLinkToken, exchangeCardLinkToken, getPlaidStatus, listCardConnections,
  plaidSyncKey, refreshCardLinkToken, syncAmexConnection, syncCardConnection, type PlaidCardConnection,
} from '../api/plaid'
import { additionalPlaidCardBanks } from '../utils/transactionSources'
import AmexPlaidConnection from './AmexPlaidConnection'

type ConnectionId = number | 'amex'
type LinkState = { connectionId?: ConnectionId; token: string }
type LinkFeedback = { message: string; error?: boolean }
const LINK_KEY = 'split-plaid-card-link'
const LEGACY_AMEX_KEY = 'split-plaid-link-token'

function readLinkState(): LinkState | null {
  if (!new URLSearchParams(window.location.search).has('oauth_state_id')) return null
  try {
    const state = JSON.parse(localStorage.getItem(LINK_KEY) ?? 'null')
    if (typeof state?.token === 'string') return state
    const token = localStorage.getItem(LEGACY_AMEX_KEY)
    return token ? { token } : null
  } catch {
    return null
  }
}

function errorText(error: unknown) {
  const detail = isAxiosError(error) ? error.response?.data?.detail : undefined
  if (typeof detail === 'string') return detail
  if (typeof detail?.message === 'string') return detail.message
  return error instanceof Error ? error.message : 'Sync could not be completed.'
}

export default function PlaidConnections({ latestAmexDate }: {
  latestAmexDate?: string | null
}) {
  const queryClient = useQueryClient()
  const location = useLocation()
  const navigate = useNavigate()
  const connections = useQuery({ queryKey: ['plaid-cards'], queryFn: listCardConnections })
  const plaidStatus = useQuery({ queryKey: ['plaid-status'], queryFn: getPlaidStatus })
  const canLink = Boolean(plaidStatus.data?.configured && plaidStatus.data.can_link !== false)
  const syncing = useIsMutating({ mutationKey: plaidSyncKey }) > 0
  const [linkState, setLinkState] = useState<LinkState | null>(readLinkState)
  const resumeToken = useRef(linkState?.token)
  const exchanging = useRef(false)
  const [feedback, setFeedback] = useState<LinkFeedback | null>(() => location.state?.plaidFeedback ?? null)

  function finishLink(result: LinkFeedback | null = null) {
    exchanging.current = false
    localStorage.removeItem(LINK_KEY)
    localStorage.removeItem(LEGACY_AMEX_KEY)
    setLinkState(null)
    setFeedback(result)
    const url = new URL(window.location.href)
    if (url.searchParams.has('oauth_state_id')) {
      url.searchParams.delete('oauth_state_id')
      navigate({ pathname: '/connections', search: url.search }, { replace: true, state: { plaidFeedback: result } })
    }
  }

  const exchange = useMutation({
    mutationFn: async ({ token, name }: { token: string; name?: string }) => {
      const bank = await exchangeCardLinkToken(token, name)
      await queryClient.invalidateQueries({ queryKey: [bank === 'amex' ? 'plaid-status' : 'plaid-cards'] })
      return bank
    },
    onSuccess: bank => finishLink({ message: bank === 'amex'
      ? 'Connected. Use Sync to import transactions.'
      : 'Connected. Choose cards and a start date before syncing.' }),
    onError: error => finishLink({ message: errorText(error), error: true }),
  })
  const startLink = useMutation({
    mutationFn: async (connectionId?: ConnectionId) => ({
      connectionId,
      token: connectionId === undefined ? await createCardLinkToken() : await refreshCardLinkToken(connectionId),
    }),
    onSuccess: state => {
      localStorage.removeItem(LEGACY_AMEX_KEY)
      localStorage.setItem(LINK_KEY, JSON.stringify(state))
      setLinkState(state)
    },
  })
  const link = usePlaidLink({
    token: linkState?.token ?? null,
    receivedRedirectUri: linkState && linkState.token === resumeToken.current ? window.location.href : undefined,
    onSuccess: (publicToken, metadata) => {
      if (linkState?.connectionId !== undefined) {
        finishLink({ message: 'Reconnected. Use Sync to import new purchases.' })
      } else if (publicToken) {
        exchanging.current = true
        setLinkState(null)
        exchange.mutate({ token: publicToken, name: metadata.institution?.name })
      } else {
        finishLink({ message: 'Plaid didn’t return a connection. Try again.', error: true })
      }
    },
    onExit: error => {
      if (exchanging.current) return
      finishLink(error ? { message: error.display_message || 'Plaid Link closed with an error. Try again.', error: true } : null)
    },
  })
  useEffect(() => { if (linkState && link.ready) link.open() }, [linkState, link.ready, link.open])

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
      results.forEach((result, index) => {
        if (result.status === 'fulfilled') inserted += result.value.inserted
        else issues.push(`${jobs[index].label}: ${errorText(result.reason)}`)
      })
      return { inserted, issues, attempted: results.length, succeeded: results.filter(result => result.status === 'fulfilled').length }
    },
    onSuccess: async () => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['plaid-cards'] }),
        queryClient.invalidateQueries({ queryKey: ['pending'] }),
        queryClient.invalidateQueries({ queryKey: ['last-date'] }),
      ])
    },
  })
  const hasReadyConnection = plaidStatus.data?.connected || connections.data?.some(card => card.import_from)
  const linkBusy = startLink.isPending || exchange.isPending || linkState !== null
  const linkError = startLink.error

  function openLink(connectionId?: ConnectionId) {
    exchange.reset()
    setFeedback(null)
    startLink.mutate(connectionId)
  }

  return (
    <Card withBorder radius="lg" p="lg">
      <Stack gap="sm">
        <Group justify="space-between" align="flex-start">
          <div>
            <Text size="sm" c="dimmed">Both users can sync linked cards. Sign in as the card owner to link a bank.</Text>
          </div>
          <Group gap="xs">
            {canLink && <Button variant="default" disabled={linkBusy || syncing} onClick={() => openLink()}>Add bank</Button>}
            {hasReadyConnection && <Button disabled={syncing || linkBusy || connections.isLoading || plaidStatus.isLoading || connections.isError || plaidStatus.isError} loading={syncAll.isPending}
              onClick={() => syncAll.mutate()}>Sync all</Button>}
          </Group>
        </Group>
        {(connections.isLoading || plaidStatus.isLoading) && <Text size="sm" c="dimmed">Checking connections…</Text>}
        {plaidStatus.isError && <Alert color="red">Couldn’t check Plaid status. <Button size="compact-sm" variant="subtle" onClick={() => plaidStatus.refetch()}>Retry</Button></Alert>}
        {connections.isError && <Alert color="red">Couldn’t load card connections. <Button size="compact-sm" variant="subtle" onClick={() => connections.refetch()}>Retry</Button></Alert>}
        {plaidStatus.data?.configured === false && <Alert color="orange">Plaid isn’t configured on the backend.</Alert>}
        {plaidStatus.data?.can_link === false && <Text size="xs" c="dimmed">Local test mode: sync existing connections.</Text>}
        {plaidStatus.data?.connected && <AmexPlaidConnection data={plaidStatus.data} latestDate={latestAmexDate}
          syncDisabled={syncing || linkBusy}
          onReconnect={canLink && plaidStatus.data.can_reconnect_amex ? () => openLink('amex') : undefined} />}
        {connections.data?.map(connection => (
          <ConnectedCard key={connection.id} connection={connection} canLink={canLink}
            reconnectDisabled={linkBusy || syncing} onReconnect={() => openLink(connection.id)} />
        ))}
        {syncAll.data && <Alert color={syncAll.data.issues.length ? 'orange' : 'blue'}>
          <Text size="sm">{syncAll.data.succeeded} of {syncAll.data.attempted} ready connections synced · {syncAll.data.inserted} new transactions</Text>
          {syncAll.data.issues.map((issue, index) => <Text key={index} size="sm">{issue}</Text>)}
        </Alert>}
        {linkError ? <Alert color="red">{errorText(linkError)}</Alert> :
          feedback && <Alert color={feedback.error ? 'red' : 'blue'}>{feedback.message}</Alert>}
      </Stack>
    </Card>
  )
}

function ConnectedCard({ connection, onReconnect, reconnectDisabled, canLink }: {
  connection: PlaidCardConnection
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
    mutationKey: plaidSyncKey,
    mutationFn: () => syncCardConnection(connection.id),
    onSuccess: async result => {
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
