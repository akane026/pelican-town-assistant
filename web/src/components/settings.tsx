import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from './ui/dialog';
import { Tabs, TabsContent, TabsList, TabsTrigger } from './ui/tabs';
import { ErrorState, Loading } from './feedback';
import { useBootstrap } from '@/hooks/use-workbench';
import type { ExecutionMode } from '@/lib/types';
import { ConnectionSettings } from './connection-settings';
import './settings.css';

export default function Settings({
  onClose,
  mode,
  setMode,
}: {
  onClose: () => void;
  mode: ExecutionMode;
  setMode: (mode: ExecutionMode) => void;
}) {
  const bootstrap = useBootstrap();
  return (
    <Dialog open onOpenChange={(value) => !value && onClose()}>
      <DialogContent className="town-dialog settings-dialog">
        <DialogHeader>
          <DialogTitle>农场设置</DialogTitle>
          <DialogDescription className="sr-only">模型服务与新对话的知识版本</DialogDescription>
        </DialogHeader>
        <Tabs defaultValue="connection">
          <TabsList className="segmented settings-tabs" aria-label="设置分类">
            <TabsTrigger value="connection">模型连接</TabsTrigger>
            <TabsTrigger value="knowledge">知识版本</TabsTrigger>
          </TabsList>
          <TabsContent value="connection" forceMount>
            <ConnectionSettings onSaved={onClose} />
          </TabsContent>
          <TabsContent value="knowledge" className="settings-section">
            {bootstrap.isLoading ? (
              <Loading text="正在读取知识版本…" />
            ) : bootstrap.error ? (
              <ErrorState error={bootstrap.error} retry={() => void bootstrap.refetch()} />
            ) : (
              <label>
                新对话使用的知识
                <select
                  value={mode}
                  onChange={(event) => setMode(event.target.value as ExecutionMode)}
                >
                  <option value="candidate_diagnostic">候选知识 · 诊断体验</option>
                  <option value="released" disabled={!bootstrap.data?.released}>
                    已审核知识
                  </option>
                </select>
              </label>
            )}
          </TabsContent>
        </Tabs>
      </DialogContent>
    </Dialog>
  );
}
