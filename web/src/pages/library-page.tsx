import './library-page.css';
import { PixelBook, PixelScroll, PixelGlobe } from '@/components/pixel-icons';
import { useState } from 'react';
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowLeft, Plus, Search, Pencil, Trash2 } from 'lucide-react';
import { api, queryString, safeSourceUrl } from '@/lib/api';
import type { LibraryDetail, LibraryList } from '@/lib/library';
import { buildStatus } from '@/lib/library';
import { useBootstrap } from '@/hooks/use-workbench';
import { useAuth } from '@/components/auth';
import { ErrorState, Loading, EmptyState, useAction } from '@/components/feedback';
import { Button } from '@/components/ui/button';
import { LibraryImport } from '@/components/library-import';
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
} from '@/components/ui/dialog';

function date(value: string) {
  return new Date(value).toLocaleString('zh-CN', { dateStyle: 'short', timeStyle: 'short' });
}

export default function LibraryPage({ canReview = false }: { canReview?: boolean }) {
  const { sourceId } = useParams();
  const [importOpen, setImportOpen] = useState(false);
  return (
    <div className="page library-page">
      {sourceId ? (
        <>
          <LibraryHeading />
          <SourceDetail key={sourceId} sourceId={sourceId} />
        </>
      ) : (
        <SourceList canReview={canReview} onImport={() => setImportOpen(true)} />
      )}
      {importOpen && <LibraryImport onClose={() => setImportOpen(false)} />}
    </div>
  );
}

function LibraryHeading({ onImport }: { onImport?: () => void }) {
  return (
    <div className="page-heading">
      <h1>
        <PixelBook /> 知识资料
      </h1>
      {onImport && (
        <Button className="town-button" onClick={onImport}>
          <Plus size={18} /> 添加资料
        </Button>
      )}
    </div>
  );
}

function SourceList({ onImport, canReview }: { onImport: () => void; canReview: boolean }) {
  const [params, setParams] = useSearchParams();
  const query = params.get('q') || '';
  const kind = params.get('kind') || '';
  const offset = Math.max(0, Number(params.get('offset')) || 0);
  const result = useQuery({
    queryKey: ['library', query, kind, offset],
    queryFn: ({ signal }) =>
      api<LibraryList>(`/library?${queryString({ q: query, kind, offset })}`, undefined, signal),
  });
  const boot = useBootstrap();
  const snapshot = boot.data?.snapshot;
  const hasFilters = Boolean(query || kind);
  const hasSources = Boolean(result.data?.total);
  const showFilters = hasFilters || hasSources;
  return (
    <>
      <LibraryHeading onImport={showFilters ? onImport : undefined} />
      {boot.data && (
        <div className="library-notice" role="status">
          {snapshot ? (
            <span>
              服务端{boot.data.released ? '有已发布版本，当前加载的' : '仅有候选'}图谱
              {' '}{snapshot.snapshot_id.slice(0, 8)}
              {snapshot.counts && `，含 ${snapshot.counts.entities} 个实体、${snapshot.counts.relations} 条关系`}。
              已导入快照中的 Wiki 来源可从回答引用查看。下方只列可编辑资料。
              <Link to="/graph">查看物品图谱 →</Link>
            </span>
          ) : (
            <span>服务端尚未加载图谱。请导入知识快照，或添加资料后由管理员构图。</span>
          )}
        </div>
      )}
      {(showFilters || (result.data && canReview)) && (
        <div className="library-notice">
          {canReview ? (
            <>
              资料变更后需重新构图，才会用于回答<Link to="/knowledge">审核与发布 →</Link>
            </>
          ) : (
            '上传的资料由管理员处理，待构图的资料暂不用于问答'
          )}
        </div>
      )}
      {showFilters && (
        <form
          className="library-toolbar"
          key={`${query}:${kind}`}
          onSubmit={(event) => {
            event.preventDefault();
            const form = new FormData(event.currentTarget);
            setParams({
              q: String(form.get('q') || '').trim(),
              kind: String(form.get('kind') || ''),
            });
          }}
        >
          <label className="library-search">
            <Search size={18} />
            <input
              name="q"
              aria-label="搜索知识资料"
              maxLength={200}
              defaultValue={query}
              placeholder="搜索资料名称或正文…"
            />
          </label>
          <select name="kind" aria-label="资料类型" defaultValue={kind}>
            <option value="">全部类型</option>
            <option value="file">本地文件</option>
            <option value="web">网页</option>
          </select>
          <Button className="town-button secondary">搜索</Button>
        </form>
      )}
      {result.isLoading ? (
        <Loading text="正在打开知识书架…" />
      ) : result.error ? (
        <ErrorState error={result.error} retry={() => void result.refetch()} />
      ) : result.data?.items.length ? (
        <>
          <div className="library-list" aria-label="知识资料列表">
            <div className="library-list-heading">
              <span>资料 / 来源</span>
              <span>状态</span>
              <span>最后更新</span>
              <span />
            </div>
            {result.data.items.map((source) => (
              <Link className="library-row" key={source.id} to={`/library/${source.id}`}>
                <div className="library-row-title">
                  <span className="library-source-icon">
                    {source.kind === 'web' ? <PixelGlobe /> : <PixelScroll />}
                  </span>
                  <div>
                    <strong>{source.title}</strong>
                    <small>
                      {source.kind === 'web' ? source.url : source.filename} ·{' '}
                      {(source.characters || 0).toLocaleString()} 字
                    </small>
                  </div>
                </div>
                <span className="library-badge">{buildStatus(source.status)}</span>
                <time dateTime={source.updated_at}>{date(source.updated_at)}</time>
                <span className="library-open">查看 →</span>
              </Link>
            ))}
          </div>
          <div className="library-pagination">
            <span>共 {result.data.total} 份资料</span>
            <div className="button-row">
              <Button
                className="town-button secondary"
                disabled={offset === 0}
                onClick={() =>
                  setParams({ q: query, kind, offset: String(Math.max(0, offset - 20)) })
                }
              >
                上一页
              </Button>
              <Button
                className="town-button secondary"
                disabled={offset + result.data.limit >= result.data.total}
                onClick={() => setParams({ q: query, kind, offset: String(offset + 20) })}
              >
                下一页
              </Button>
            </div>
          </div>
        </>
      ) : (
        <EmptyState
          icon={<PixelBook size={64} />}
          title={showFilters ? '没有找到符合条件的资料' : '添加第一份农场资料'}
          action={
            showFilters ? (
              <Button className="town-button secondary" onClick={() => setParams({})}>
                {hasFilters ? '清除筛选' : '返回第一页'}
              </Button>
            ) : (
              <Button className="town-button" onClick={onImport}>
                添加资料
              </Button>
            )
          }
        >
          {showFilters ? '可以重新搜索或查看全部资料。' : '上传文件或导入网页。资料待管理员处理。'}
        </EmptyState>
      )}
    </>
  );
}

function SourceDetail({ sourceId }: { sourceId: string }) {
  const result = useQuery({
    queryKey: ['library-source', sourceId],
    queryFn: ({ signal }) =>
      api<LibraryDetail>(`/library/source?${queryString({ id: sourceId })}`, undefined, signal),
  });
  if (result.isLoading) return <Loading />;
  if (result.error) return <ErrorState error={result.error} retry={() => void result.refetch()} />;
  return (
    result.data && <SourceReader key={`${sourceId}:${result.data.revision}`} source={result.data} />
  );
}

function SourceReader({ source }: { source: LibraryDetail }) {
  const auth = useAuth();
  const [editing, setEditing] = useState(false);
  const [raw, setRaw] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const { run, pending, notify } = useAction();
  const client = useQueryClient();
  const navigate = useNavigate();
  async function refresh() {
    await Promise.all([
      client.invalidateQueries({ queryKey: ['library'] }),
      client.invalidateQueries({ queryKey: ['library-source', source.id] }),
    ]);
  }
  return (
    <>
      <Link className="text-link library-back" to="/library">
        <ArrowLeft size={17} /> 返回资料列表
      </Link>
      <section className="paper-panel library-reader">
        <div className="library-detail-heading">
          <div>
            <span className="library-badge">
              {source.status === 'pending_build'
                ? '待构图 · 尚未用于问答'
                : buildStatus(source.status)}
            </span>
            <h2>{source.title}</h2>
            <p className="muted">
              {source.kind === 'web' ? '网页快照' : source.filename} · 第 {source.revision} 版 ·{' '}
              {date(source.updated_at)}
            </p>
          </div>
          {source.can_edit && !editing && (
            <div className="button-row">
              {auth.data?.user?.role === 'admin' &&
                /\.html?$/i.test(source.filename) &&
                (source.status === 'pending_build' || source.status === 'changed_since_build') && (
                  <Button
                    className="town-button"
                    disabled={pending}
                    onClick={() => {
                      void run(async () => {
                        const result = await api<{
                          snapshot_id: string;
                          sources: { unavailable_image_urls: string[] }[];
                        }>('/library/build', {
                          sources: [{ id: source.id, revision: source.revision }],
                        });
                        await Promise.all([
                          refresh(),
                          ...['bootstrap', 'graph', 'entity-search', 'record', 'review'].map(
                            (key) => client.invalidateQueries({ queryKey: [key] }),
                          ),
                        ]);
                        const missing = result.sources[0]?.unavailable_image_urls.length || 0;
                        const note = missing ? ` 页面中有 ${missing} 个图片地址未取得。` : '';
                        notify(
                          `已启用候选快照 ${result.snapshot_id.slice(0, 12)}，新建候选对话即可使用。${note}`,
                        );
                      });
                    }}
                  >
                    {pending ? '处理中…' : '构图并启用候选'}
                  </Button>
                )}
              <Button className="town-button secondary" onClick={() => setEditing(true)}>
                <Pencil size={16} /> 编辑
              </Button>
              <Button className="town-button secondary" onClick={() => setDeleteOpen(true)}>
                <Trash2 size={16} /> 删除
              </Button>
            </div>
          )}
        </div>
        {source.url && (
          <a
            className="text-link library-url"
            href={safeSourceUrl(source.url)}
            target="_blank"
            rel="noreferrer"
          >
            查看原网页：{source.url}
          </a>
        )}
        {editing ? (
          <form
            className="library-form"
            onSubmit={(event) => {
              event.preventDefault();
              const data = new FormData(event.currentTarget);
              void run(async () => {
                await api('/library/update', {
                  id: source.id,
                  revision: source.revision,
                  title: String(data.get('title')),
                  content: String(data.get('content')),
                });
                await refresh();
                setEditing(false);
                notify('资料已保存；已有知识快照保持原样。');
              });
            }}
          >
            <label>
              资料名称
              <input
                name="title"
                maxLength={160}
                required
                defaultValue={source.title}
                disabled={pending}
              />
            </label>
            <label>
              原始内容
              <textarea
                name="content"
                className="library-editor"
                rows={18}
                required
                defaultValue={source.content}
                disabled={pending}
                spellCheck={false}
              />
            </label>
            <div className="button-row">
              <Button className="town-button" disabled={pending}>
                {pending ? '保存中…' : '保存修改'}
              </Button>
              <Button
                type="button"
                className="town-button secondary"
                disabled={pending}
                onClick={() => setEditing(false)}
              >
                取消编辑
              </Button>
            </div>
          </form>
        ) : (
          <>
            <div className="button-row library-reader-tabs" aria-label="内容视图">
              <button className="chip" aria-pressed={!raw} onClick={() => setRaw(false)}>
                正文
              </button>
              <button className="chip" aria-pressed={raw} onClick={() => setRaw(true)}>
                原始内容
              </button>
            </div>
            <pre
              className="library-content"
              tabIndex={0}
              aria-label={raw ? '原始内容' : '资料正文'}
            >
              {raw ? source.content : source.text_content}
            </pre>
          </>
        )}
      </section>
      <Dialog
        open={deleteOpen}
        onOpenChange={(open) => {
          if (!pending) setDeleteOpen(open);
        }}
      >
        <DialogContent className="town-dialog library-dialog">
          <DialogHeader>
            <DialogTitle>删除这份资料？</DialogTitle>
            <DialogDescription>
              「{source.title}
              」的本地副本将被删除，无法撤销。已经生成的知识快照和历史对话不会被删除。
            </DialogDescription>
          </DialogHeader>
          <div className="button-row">
            <Button
              className="town-button secondary"
              disabled={pending}
              onClick={() => setDeleteOpen(false)}
            >
              保留资料
            </Button>
            <Button
              className="town-button"
              disabled={pending}
              onClick={() =>
                void run(async () => {
                  await api('/library/delete', { id: source.id, revision: source.revision });
                  client.removeQueries({ queryKey: ['library-source', source.id] });
                  await client.invalidateQueries({ queryKey: ['library'] });
                  navigate('/library');
                  notify('资料已删除。');
                })
              }
            >
              {pending ? '删除中…' : '确认删除'}
            </Button>
          </div>
        </DialogContent>
      </Dialog>
    </>
  );
}
