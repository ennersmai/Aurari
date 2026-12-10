import Head from 'next/head';
import DashboardPage from '@/components/dashboard/DashboardPage';

export default function Dashboard() {
  return (
    <>
      <Head><title>Dashboard - Aura</title></Head>
      <DashboardPage />
    </>
  );
}
