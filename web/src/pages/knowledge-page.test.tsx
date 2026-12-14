// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { FeedbackProvider } from '@/components/feedback';
import KnowledgePage from './knowledge-page';

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it('filters held records, explains the hold and allows deferral but not approval', async () => {
  const record = {
    id: 'relation:test',
    predicate: 'grows from',
    subject: 'entity:Plant',
    object: 'entity:Seed',
  };
  const fetcher = vi.fn(async (url: string) => {
    const data = url.includes('/bootstrap')
      ? { snapshot: { snapshot_id: 'v1' }, rules: [] }
      : url.includes('/record?')
        ? {
            record,
            quarantined: true,
            schema_hold: 'UNKNOWN_PREDICATE',
            snapshot_id: 'v1',
            assets: [],
            evidence: [],
          }
        : {
            quarantined_count: 1,
            total: 1,
            items: [{ record, quarantined: true }],
            decisions_count: 0,
          };
    return new Response(JSON.stringify(data), { headers: { 'content-type': 'application/json' } });
  });
  vi.stubGlobal('fetch', fetcher);
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <MemoryRouter initialEntries={['/knowledge?tab=review']}>
        <FeedbackProvider>
          <KnowledgePage />
        </FeedbackProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  fireEvent.click(await screen.findByRole('checkbox', { name: /仅看隔离记录/ }));
  await waitFor(() =>
    expect(fetcher.mock.calls.some(([url]) => url.includes('quarantined=1'))).toBe(true),
  );
  fireEvent.click(await screen.findByRole('button', { name: /已隔离/ }));
  await screen.findByText(/映射到已定义的谓词/);
  fireEvent.change(screen.getByRole('textbox', { name: /审核意见/ }), {
    target: { value: '需要进一步核对' },
  });
  expect((screen.getByRole('button', { name: '批准此条' }) as HTMLButtonElement).disabled).toBe(
    true,
  );
  expect((screen.getByRole('button', { name: '保留待审' }) as HTMLButtonElement).disabled).toBe(
    false,
  );
});
