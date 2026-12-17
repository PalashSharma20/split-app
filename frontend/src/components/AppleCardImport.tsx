import { Alert, Box, Button, Card, FileButton, Group, Modal, NativeSelect, Stack, Table, Text, TextInput } from '@mantine/core'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { isAxiosError } from 'axios'
import { useRef, useState } from 'react'
import { getAppleCardOwners, importAppleCard } from '../api/appleCard'
import { parseAppleCardCsv } from '../utils/appleCardCsv'
import { fmt } from '../utils/calculations'

function overlapStart(isoDate: string) {
  const date = new Date(`${isoDate}T00:00:00Z`)
  date.setUTCDate(date.getUTCDate() - 7)
  return date.toISOString().slice(0, 10)
}

export default function AppleCardImport() {
  const queryClient = useQueryClient()
  const owners = useQuery({ queryKey: ['apple-card-owners'], queryFn: getAppleCardOwners })
  const resetFile = useRef<() => void>(null)
  const [preview, setPreview] = useState<ReturnType<typeof parseAppleCardCsv> | null>(null)
  const [owner, setOwner] = useState<string | null>(null)
  const [start, setStart] = useState('')
  const [fileError, setFileError] = useState<string | null>(null)
  const [message, setMessage] = useState<string | null>(null)
  const importCsv = useMutation({
    mutationFn: importAppleCard,
    onSuccess: async result => {
      setPreview(null)
      setMessage(`${result.inserted} queued for review · ${result.duplicates} already imported`)
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['pending'] }),
        queryClient.invalidateQueries({ queryKey: ['apple-card-owners'] }),
      ])
    },
  })

  async function chooseFile(file: File) {
    resetFile.current?.()
    setFileError(null)
    setMessage(null)
    importCsv.reset()
    try {
      if (file.size > 1024 * 1024) throw new Error('Export a smaller file (up to 1 MB).')
      const data = parseAppleCardCsv(await file.text())
      if (!data.rows.length) throw new Error('This file has no purchases or refunds to import.')
      const match = owners.data?.find(person => person.name.trim().toLowerCase() === data.purchasedBy?.toLowerCase())
      setOwner(match ? String(match.id) : null)
      setStart(data.rows.map(row => row.date).sort()[0])
      setPreview(data)
    } catch (error) {
      setFileError(error instanceof Error ? error.message : 'Could not read the Apple Card CSV.')
    }
  }

  const rows = preview?.rows.filter(row => row.cleared_on >= start) ?? []
  const distinctRows = new Set(rows.map(row => JSON.stringify(row)))
  const errorDetail = isAxiosError(importCsv.error) ? importCsv.error.response?.data?.detail : null
  return (
    <Card withBorder radius="lg" p="lg">
      <Group justify="space-between">
        <Text fw={700}>Import Apple Card transactions</Text>
        <FileButton resetRef={resetFile} onChange={file => { if (file) void chooseFile(file) }} accept=".csv,text/csv">
          {props => <Button {...props} variant="default" disabled={!owners.data?.length}>Choose Apple Card CSV</Button>}
        </FileButton>
      </Group>
      <Stack gap={4} mt="xs">
        {owners.data?.map(person => (
          <Text key={person.id} size="sm">
            {person.name} · {person.latest_cleared_on
              ? `Last clearing date ${person.latest_cleared_on}. Start your next export on ${overlapStart(person.latest_cleared_on)}.`
              : 'First export: start on the first day you haven’t already recorded.'}
          </Text>
        ))}
      </Stack>
      {owners.isError && <Alert color="red" mt="xs">Couldn’t load Apple Card owners. <Button variant="subtle" size="compact-sm" onClick={() => owners.refetch()}>Retry</Button></Alert>}
      {fileError && <Alert color="red" mt="xs">{fileError}</Alert>}
      {message && <Alert color="blue" mt="xs">{message}</Alert>}

      <Modal opened={preview !== null} onClose={() => { if (!importCsv.isPending) setPreview(null) }} title="Preview Apple Card import" centered>
        {preview && <Stack>
          <NativeSelect
            label="Apple Card owner"
            description={preview.purchasedBy ? `Purchased by ${preview.purchasedBy} in the export` : undefined}
            size="lg"
            data={[
              { value: '', label: 'Select an owner' },
              ...(owners.data ?? []).map(person => ({ value: String(person.id), label: person.name })),
            ]}
            value={owner ?? ''}
            onChange={event => setOwner(event.currentTarget.value || null)}
            disabled={importCsv.isPending}
          />
          <TextInput label="Include charges cleared on or after" type="date" size="lg" value={start} onChange={event => setStart(event.currentTarget.value)} disabled={importCsv.isPending} />
          <Text size="sm" c="dimmed">{rows.length} purchases and refunds · {preview.skipped} payments or other adjustments excluded</Text>
          {distinctRows.size < rows.length && <Alert color="yellow">Some rows have identical details. Check that they are separate charges before importing.</Alert>}
          <Table>
            <Table.Thead><Table.Tr><Table.Th>Date</Table.Th><Table.Th>Merchant</Table.Th><Table.Th>Amount</Table.Th></Table.Tr></Table.Thead>
            <Table.Tbody>{rows.slice(0, 8).map((row, index) => (
              <Table.Tr key={index}><Table.Td>{row.date}</Table.Td><Table.Td>{row.merchant}</Table.Td><Table.Td>{fmt(Number(row.amount))}</Table.Td></Table.Tr>
            ))}</Table.Tbody>
          </Table>
          {rows.length > 8 && <Text size="xs" c="dimmed">Showing the first 8 rows.</Text>}
          {importCsv.error && <Alert color="red">{typeof errorDetail === 'string' ? errorDetail : 'Couldn’t import the statement. Please try again.'}</Alert>}
          <Box bg="var(--mantine-color-body)" py="xs" pos="sticky" bottom={0}>
            <Button
              fullWidth
              loading={importCsv.isPending}
              disabled={!owner || !start || !rows.length}
              onClick={() => importCsv.mutate({ owner_id: Number(owner), purchased_by: preview.purchasedBy, rows })}
            >
              Import into Review
            </Button>
          </Box>
        </Stack>}
      </Modal>
    </Card>
  )
}
