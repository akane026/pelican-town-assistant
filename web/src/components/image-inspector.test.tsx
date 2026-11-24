// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { setCsrf } from '@/lib/api';
import type { Task } from '@/lib/types';
import { ImageInspector } from './image-inspector';

afterEach(() => {
  cleanup();
  setCsrf('');
  vi.unstubAllGlobals();
});

it('keeps rejected matches out of the choices and resets manual results on a new selection', async () => {
  let status = 'UNKNOWN';
  setCsrf('test-token');
  const task: Task = {
    task_id: 'task',
    revision: 0,
    snapshot_id: 'snapshot',
    execution_mode: 'candidate_diagnostic',
    inputs: {},
    status: 'READY',
    created_at: '',
    inventory_plan_copy: {},
    selected_regions: [],
    uploaded_images: [{ image_id: 'upload', width: 120, height: 80 }],
  };
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) => {
      const payload = url.includes('/region')
        ? {
            region: { region_id: 'region', image_id: 'upload', bbox: [0, 0, 1, 1] },
            task_revision: 1,
            match: {
              status,
              candidates: [{ entity_id: 'entity:Potato', name: 'Potato', distance: 0.32 }],
            },
          }
        : { entities: [{ entity_id: 'entity:Pumpkin', name: 'Pumpkin' }] };
      return Response.json(payload);
    }),
  );
  render(
    <QueryClientProvider client={new QueryClient()}>
      <ImageInspector task={task} busy={false} />
    </QueryClientProvider>,
  );
  const recognize = screen.getByRole('button', { name: '识别整张图片' });
  fireEvent.click(recognize);
  const search = await screen.findByRole('textbox', { name: '搜索正确物品' });
  expect(screen.queryByRole('button', { name: 'Potato' })).not.toBeInTheDocument();
  expect(screen.getByText(/没有可靠的匹配/)).toBeInTheDocument();
  fireEvent.change(search, { target: { value: 'Pumpkin' } });
  fireEvent.click(screen.getByRole('button', { name: '搜索' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Pumpkin' }));
  expect(screen.getByRole('button', { name: '确认所选物品' })).toBeEnabled();
  status = 'NEEDS_CONFIRMATION';
  fireEvent.click(recognize);
  expect(await screen.findByRole('button', { name: 'Potato' })).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Pumpkin' })).not.toBeInTheDocument();
  expect(screen.getByRole('textbox', { name: '搜索正确物品' })).toHaveValue('');
  expect(screen.getByRole('button', { name: '确认所选物品' })).toBeDisabled();
});
