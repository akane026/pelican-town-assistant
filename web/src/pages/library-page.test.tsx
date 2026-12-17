// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { FeedbackProvider } from '@/components/feedback';
import { bootstrap } from '@/lib/api';
import type { LibraryDetail } from '@/lib/library';
import LibraryPage from './library-page';

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it('uploads, opens, edits, searches and deletes a source through the API', async () => {
  let row: LibraryDetail | null = null;
  const fetcher = vi.fn(async (url: string, options?: RequestInit) => {
    const body = options?.body ? JSON.parse(String(options.body)) : {};
    let result: unknown;
    if (url === '/api/bootstrap') result = { csrf: 'test-csrf', snapshot: { snapshot_id: '1234abcd1234', counts: { entities: 12, relations: 14 } } };
    else if (url === '/api/auth')
      result = { csrf: 'test-csrf', user: { id: 'resident', role: 'user' } };
    else if (url === '/api/library/create') {
      expect(body.filename).toBe('notes.txt');
      expect(body.data).toBe(btoa('test original'));
      expect(options?.headers).toMatchObject({ 'X-CSRF-Token': 'test-csrf' });
      row = {
        id: 'test-source',
        title: '春季笔记',
        kind: 'file',
        filename: body.filename,
        content: 'test original',
        text_content: 'test original',
        url: '',
        revision: 1,
        status: 'pending_build',
        can_edit: true,
        created_at: '2026-11-22',
        updated_at: '2026-11-22',
      };
      result = row;
    } else if (url === '/api/library/update') {
      expect(body.revision).toBe(1);
      row = {
        ...row!,
        title: body.title,
        content: body.content,
        text_content: body.content,
        revision: 2,
      };
      result = row;
    } else if (url === '/api/library/delete') {
      expect(body.revision).toBe(2);
      row = null;
      result = { status: 'DELETED' };
    } else if (url.startsWith('/api/library/source')) result = row;
    else {
      const query = new URLSearchParams(url.split('?')[1]).get('q') || '';
      const items = row && row.text_content.includes(query) ? [row] : [];
      result = { items, total: items.length, offset: 0, limit: 20 };
    }
    return new Response(JSON.stringify(result), {
      headers: { 'content-type': 'application/json' },
    });
  });
  vi.stubGlobal('fetch', fetcher);
  await bootstrap();
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/library']}>
        <FeedbackProvider>
          <Routes>
            <Route path="/library" element={<LibraryPage />} />
            <Route path="/library/:sourceId" element={<LibraryPage />} />
          </Routes>
        </FeedbackProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  expect(await screen.findByText('添加第一份农场资料')).toBeInTheDocument();
  expect(await screen.findByText(/仅有候选图谱 1234abcd，含 12 个实体、14 条关系/)).toBeInTheDocument();
  expect(screen.getAllByRole('button', { name: '添加资料' })).toHaveLength(1);
  expect(screen.queryByRole('textbox', { name: '搜索知识资料' })).not.toBeInTheDocument();
  expect(screen.queryByRole('link', { name: /审核与发布/ })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '添加资料' }));
  fireEvent.change(screen.getByLabelText('资料名称（选填）'), { target: { value: '春季笔记' } });
  fireEvent.change(screen.getByLabelText(/选择知识文件/), {
    target: { files: [new File(['test original'], 'notes.txt', { type: 'text/plain' })] },
  });
  // jsdom's files assignment does not update native file-input validity.
  fireEvent.submit(screen.getByRole('button', { name: '保存资料' }).closest('form')!);
  expect(await screen.findByRole('heading', { name: '春季笔记' })).toBeInTheDocument();
  expect(screen.getByLabelText('资料正文')).toHaveTextContent('test original');
  expect(screen.getByText('待构图 · 尚未用于问答')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '编辑' }));
  fireEvent.change(screen.getByLabelText('资料名称'), { target: { value: '新的笔记' } });
  fireEvent.change(screen.getByLabelText('原始内容'), { target: { value: 'updated text' } });
  fireEvent.click(screen.getByRole('button', { name: '保存修改' }));
  expect(await screen.findByRole('heading', { name: '新的笔记' })).toBeInTheDocument();
  fireEvent.click(screen.getByRole('link', { name: '返回资料列表' }));
  fireEvent.change(await screen.findByRole('textbox', { name: '搜索知识资料' }), {
    target: { value: 'updated' },
  });
  fireEvent.click(screen.getByRole('button', { name: '搜索' }));
  await waitFor(() =>
    expect(fetcher.mock.calls.some(([url]) => url.includes('q=updated'))).toBe(true),
  );
  await screen.findByRole('link', { name: /新的笔记/ });
  fireEvent.change(screen.getByRole('textbox', { name: '搜索知识资料' }), {
    target: { value: 'no matching text' },
  });
  fireEvent.click(screen.getByRole('button', { name: '搜索' }));
  expect(await screen.findByText('没有找到符合条件的资料')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '清除筛选' }));
  expect(screen.getByRole('textbox', { name: '搜索知识资料' })).toHaveValue('');
  fireEvent.click(await screen.findByRole('link', { name: /新的笔记/ }));
  fireEvent.click(await screen.findByRole('button', { name: '删除' }));
  fireEvent.click(screen.getByRole('button', { name: '确认删除' }));
  expect(await screen.findByText('添加第一份农场资料')).toBeInTheDocument();
});

it('lets a maintainer build the displayed Wiki revision and refreshes its status', async () => {
  let built = false;
  const row = {
    id: 'wiki-17',
    can_edit: true,
    title: 'Wiki article',
    filename: 'article.html',
    kind: 'file',
    url: '',
    updated_at: '2026-11-22',
    revision: 3,
    content: 'sample',
    text_content: 'sample',
  };
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, options?: RequestInit) => {
      let result: unknown;
      if (url === '/api/auth')
        result = { csrf: 'build-token', user: { id: 'manager', role: 'admin' } };
      else if (url.startsWith('/api/library/source?')) {
        result = { ...row, status: built ? 'in_candidate' : 'changed_since_build' };
      } else if (url === '/api/library/build') {
        expect(options?.headers).toMatchObject({ 'X-CSRF-Token': 'build-token' });
        expect(JSON.parse(String(options?.body))).toEqual({
          sources: [{ id: row.id, revision: 3 }],
        });
        built = true;
        result = {
          snapshot_id: '1234567890abcdef',
          sources: [{ unavailable_image_urls: ['one'] }],
        };
      } else throw new Error('Unexpected test request: ' + url);
      return Response.json(result);
    }),
  );
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/library/wiki-17']}>
        <FeedbackProvider>
          <Routes>
            <Route path="/library/:sourceId" element={<LibraryPage />} />
          </Routes>
        </FeedbackProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  fireEvent.click(await screen.findByRole('button', { name: '构图并启用候选' }));
  expect(await screen.findByText('已纳入当前候选')).toBeInTheDocument();
  expect(await screen.findByRole('status')).toHaveTextContent('1 个图片地址未取得');
  expect(screen.queryByRole('button', { name: '构图并启用候选' })).not.toBeInTheDocument();
});
