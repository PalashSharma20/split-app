import { Stack, Title } from '@mantine/core'
import { useQuery } from '@tanstack/react-query'
import { getLastTransactionDate } from '../api/transactions'
import PlaidConnections from '../components/PlaidConnections'
import AppleCardImport from '../components/AppleCardImport'

export default function ConnectionsPage() {
  const lastDate = useQuery({ queryKey: ['last-date'], queryFn: getLastTransactionDate })
  return (
    <Stack gap="lg" pb={{ base: 84, sm: 0 }}>
      <Title order={2}>Connections</Title>
      <PlaidConnections latestAmexDate={lastDate.data?.date} />
      <AppleCardImport />
    </Stack>
  )
}
