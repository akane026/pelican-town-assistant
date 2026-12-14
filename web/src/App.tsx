import { lazy, Suspense } from 'react';
import { LoginPage, useAuth } from './components/auth';
import { ErrorState, Loading } from './components/feedback';

const WorkbenchApp = lazy(() => import('./workbench-app'));

export default function App() {
  const auth = useAuth();
  if (auth.isLoading) return <Loading text="正在连接农场…" />;
  if (auth.error) return <ErrorState error={auth.error} retry={() => void auth.refetch()} />;
  if (!auth.data?.user) return <LoginPage />;
  return (
    <Suspense fallback={<Loading text="正在打开工作台…" />}>
      <WorkbenchApp user={auth.data.user} />
    </Suspense>
  );
}
