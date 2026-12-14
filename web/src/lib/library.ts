export interface LibrarySource {
  id: string;
  title: string;
  kind: 'file' | 'web';
  filename: string;
  url: string;
  revision: number;
  created_at: string;
  updated_at: string;
  status: 'pending_build' | 'in_candidate' | 'changed_since_build' | 'snapshot_unavailable';
  characters?: number;
}

export interface LibraryDetail extends LibrarySource {
  can_edit: boolean;
  content: string;
  text_content: string;
}

export interface LibraryList {
  items: LibrarySource[];
  total: number;
  offset: number;
  limit: number;
}

export function buildStatus(status: LibrarySource['status']) {
  if (status === 'snapshot_unavailable') return '候选快照校验失败';
  if (status === 'in_candidate') return '已纳入当前候选';
  if (status === 'changed_since_build') return '原文已修改 · 待重新构图';
  return '待构图';
}

export const SOURCE_FORMATS = '.txt,.md,.markdown,.html,.htm,.json,.csv';
export const MAX_SOURCE_BYTES = 2 * 1024 * 1024;

export async function encodeSource(file: File) {
  if (file.size > MAX_SOURCE_BYTES) throw new Error('每份资料不能超过 2 MB。');
  if (!SOURCE_FORMATS.split(',').some((extension) => file.name.toLowerCase().endsWith(extension))) {
    throw new Error('请选择 TXT、Markdown、HTML、JSON 或 CSV 文件。');
  }
  return new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error('无法读取文件，请重新选择。'));
    reader.onload = () => resolve(String(reader.result).split(',')[1]);
    reader.readAsDataURL(file);
  });
}
