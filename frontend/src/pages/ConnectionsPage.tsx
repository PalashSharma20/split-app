import { Button, Group, Stack, Title } from '@mantine/core'
import { useQuery } from '@tanstack/react-query'
import { IconArrowLeft } from '@tabler/icons-react'
import { Link } from 'react-router-dom'
import { getLastTransactionDate } from '../api/transactions'
import PlaidConnections from '../components/PlaidConnections'
import AppleCardImport from '../components/AppleCardImport'

export default function ConnectionsPage() {
  const lastDate = useQuery({ queryKey: ['last-date'], queryFn: getLastTransactionDate })
  return (
    <Stack gap="lg" pb={{ base: 84, sm: 0 }}>
      <Group justify="space-between">
        <Title order={2}>Connections</Title>
        <Button component={Link} to="/more" variant="subtle" leftSection={<IconArrowLeft size={16} />}>More</Button>
      </Group>
      <AppleCardImport />
      <PlaidConnections latestAmexDate={lastDate.data?.date} />
    </Stack>
  )
}
