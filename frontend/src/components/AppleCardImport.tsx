import { Alert, Anchor, Box, Button, Card, FileButton, Modal, NativeSelect, Stack, Table, Text, TextInput } from '@mantine/core'
import { IconFileImport } from '@tabler/icons-react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { isAxiosError } from 'axios'
import { useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { getAppleCardOwners, importAppleCard } from '../api/appleCard'
import { parseAppleCardCsv } from '../utils/appleCardCsv'
import { fmt } from '../utils/calculations'

function overlapStart(isoDate: string) {
  const date = new Date(`${isoDate}T00:00:00Z`)
  date.setUTCDate(date.getUTCDate() - 7)
  return date.toISOString().slice(0, 10)
}

export default function AppleCardImport({ launcher = false }: { launcher?: boolean }) {
  const queryClient = useQueryClient()
  const owners = useQuery({ queryKey: ['apple-card-owners'], queryFn: getAppleCardOwners })
  const resetFile = useRef<() => void>(null)
  const [opened, setOpened] = useState(false)
  const [preview, setPreview] = useState<ReturnType<typeof parseAppleCardCsv> | null>(null)
  const [owner, setOwner] = useState<string | null>(null)
  const [start, setStart] = useState('')
  const [fileError, setFileError] = useState<string | null>(null)
  const importCsv = useMutation({
    mutationFn: importAppleCard,
    onSuccess: async () => {
      setPreview(null)
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['pending'] }),
        queryClient.invalidateQueries({ queryKey: ['apple-card-owners'] }),
      ])
    },
  })

  async function chooseFile(file: File) {
    resetFile.current?.()
    setFileError(null)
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
  const upload = (
    <Stack gap="sm">
      <Text size="sm">
        In Wallet, open Apple Card → Card Balance → Export Transactions under Statements. Choose CSV and save it to Files.
        {' '}<Anchor href="https://support.apple.com/en-us/102284" target="_blank" rel="noopener noreferrer" size="sm">Apple’s export instructions</Anchor>
      </Text>
      <Stack gap={4}>
        {owners.data?.map(person => (
          <Text key={person.id} size="sm">
            {person.name} · {person.latest_cleared_on
              ? `Last clearing date ${person.latest_cleared_on}. Start your next export on ${overlapStart(person.latest_cleared_on)}.`
              : 'First export: start on the first day you haven’t already recorded.'}
          </Text>
        ))}
      </Stack>
      {owners.isError && <Alert color="red">Couldn’t load Apple Card owners. <Button variant="subtle" size="compact-sm" onClick={() => owners.refetch()}>Retry</Button></Alert>}
      {fileError && <Alert color="red">{fileError}</Alert>}
      {importCsv.data && (
        <Alert color="blue">
          {importCsv.data.inserted} queued for review · {importCsv.data.duplicates} already imported
          {importCsv.data.inserted > 0 && <Button component={Link} to="/review" variant="subtle" size="compact-sm">Go to Review</Button>}
        </Alert>
      )}
      <FileButton resetRef={resetFile} onChange={file => { if (file) void chooseFile(file) }} accept=".csv,text/csv">
        {props => <Button {...props} variant="default" w="fit-content" loading={owners.isLoading} disabled={!owners.data?.length || importCsv.isPending}>Choose Apple Card CSV</Button>}
      </FileButton>
    </Stack>
  )

  function close() {
    if (importCsv.isPending) return
    setOpened(false)
    setPreview(null)
  }

  return (
    <>
      {launcher ? (
        <Button variant="light" leftSection={<IconFileImport size={18} />} onClick={() => setOpened(true)}>Import Apple Card</Button>
      ) : (
        <Card withBorder radius="lg" p="lg">
          <Text fw={700} mb="xs">Import Apple Card transactions</Text>
          {upload}
        </Card>
      )}
      <Modal opened={opened || preview !== null} onClose={close} title={preview ? 'Preview Apple Card import' : 'Import Apple Card'} centered>
        {launcher && !preview && upload}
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
    </>
  )
}
