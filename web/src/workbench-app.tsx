import { lazy, Suspense, useState } from 'react';
import { Link, NavLink, Navigate, Route, Routes, matchPath, useLocation } from 'react-router-dom';
import { ChevronRight, Home, Menu, MessageCircle, Plus } from 'lucide-react';
import { AccountDialog, AccountMenu } from './components/account-menu';
import type { User } from './components/auth';
import { EmptyState, Loading } from './components/feedback';
import { Pelican } from './components/pixel-art';
import { PixelBook, PixelCalendar, PixelMap, PixelScroll } from './components/pixel-icons';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from './components/ui/dialog';
import { useBootstrap } from './hooks/use-workbench';
import { taskTitle } from './lib/format';
import type { ExecutionMode, Task } from './lib/types';
import './workbench.css';

const ChatPage = lazy(() => import('./pages/chat-page'));
const GraphPage = lazy(() => import('./pages/graph-page'));
const PlansPage = lazy(() => import('./pages/plans-page'));
const KnowledgePage = lazy(() => import('./pages/knowledge-page'));
const LibraryPage = lazy(() => import('./pages/library-page'));
const Settings = lazy(() => import('./components/settings'));

const routes = [
  {
    path: '/chat',
    detail: '/chat/:taskId',
    label: '农场助手',
    icon: MessageCircle,
    Page: ChatPage,
  },
  { path: '/graph', label: '物品图谱', icon: PixelMap, Page: GraphPage },
  {
    path: '/library',
    detail: '/library/:sourceId',
    label: '知识资料',
    icon: PixelBook,
    Page: LibraryPage,
  },
  { path: '/plans', label: '我的计划', icon: PixelCalendar, Page: PlansPage },
  {
    path: '/knowledge',
    label: '审核与发布',
    icon: PixelScroll,
    Page: KnowledgePage,
    adminOnly: true,
  },
];

const ignoreClose = () => {};

function Navigation({
  close,
  settings,
  account,
  user,
  tasks,
  historyLoading,
}: {
  close: () => void;
  settings: () => void;
  account: () => void;
  user: User;
  tasks: Task[];
  historyLoading: boolean;
}) {
  return (
    <>
      <Link className="brand" to="/chat" onClick={close}>
        <Pelican />
        <span>
          鹈鹕镇助手<small>你的农场小帮手</small>
        </span>
      </Link>
      <Link className="new-chat town-button" to="/chat" onClick={close}>
        <Plus size={21} /> 新的对话
      </Link>
      <nav aria-label="主要导航">
        {routes
          .filter((route) => !route.adminOnly || user.role === 'admin')
          .map(({ path, label, icon: Icon }) => (
            <NavLink
              key={path}
              to={path}
              onClick={close}
              className={({ isActive }) => `nav-item ${isActive ? 'active' : ''}`}
            >
              <Icon size={24} />
              {label}
            </NavLink>
          ))}
      </nav>
      <div className="recent">
        <h2>最近对话</h2>
        {tasks.length ? (
          tasks.slice(0, 12).map((task) => (
            <NavLink
              to={`/chat/${task.task_id}`}
              key={task.task_id}
              onClick={close}
              title={taskTitle(task)}
              className="history-item"
            >
              <MessageCircle size={16} />
              <span>{taskTitle(task)}</span>
            </NavLink>
          ))
        ) : (
          <p className="muted">{historyLoading ? '正在加载…' : '暂无对话'}</p>
        )}
      </div>
      <div className="sidebar-bottom">
        <AccountMenu
          user={user}
          onSettings={() => {
            close();
            settings();
          }}
          onAccount={() => {
            close();
            account();
          }}
        />
      </div>
    </>
  );
}

function RestrictedPage() {
  return (
    <div className="page">
      <EmptyState
        title="仅管理员可审核与发布"
        action={
          <Link className="chip" to="/library">
            返回知识资料
          </Link>
        }
      >
        上传的资料会保留在知识资料页。
      </EmptyState>
    </div>
  );
}

export default function WorkbenchApp({ user }: { user: User }) {
  const boot = useBootstrap();
  const { pathname } = useLocation();
  const [accountOpen, setAccountOpen] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [preferredMode, setMode] = useState<ExecutionMode>();
  const mode = preferredMode ?? (boot.data?.released ? 'released' : 'candidate_diagnostic');
  const canReview = user.role === 'admin';
  const title =
    routes.find(
      ({ path, detail }) => matchPath(path, pathname) || (detail && matchPath(detail, pathname)),
    )?.label || '农场助手';
  const navigation = {
    user,
    tasks: boot.data?.tasks ?? [],
    historyLoading: boot.isLoading,
    settings: () => setSettingsOpen(true),
    account: () => setAccountOpen(true),
  };

  return (
    <div className="app-shell">
      <a className="skip-link" href="#main-content">
        跳到主要内容
      </a>
      <aside className="sidebar">
        <Navigation {...navigation} close={ignoreClose} />
      </aside>
      <div className="main-shell">
        <header className="topbar">
          <div className="breadcrumb">
            <button
              className="menu-button icon-button"
              aria-label="打开导航"
              onClick={() => setMobileOpen(true)}
            >
              <Menu size={23} />
            </button>
            <Home size={21} className="home-icon" />
            <ChevronRight size={16} />
            <span>{title}</span>
          </div>
        </header>
        <main id="main-content" tabIndex={-1}>
          <Suspense fallback={<Loading />}>
            <Routes>
              <Route path="/" element={<Navigate to="/chat" replace />} />
              {routes.flatMap(({ path, detail, Page, adminOnly }) => {
                const screen =
                  adminOnly && !canReview ? (
                    <RestrictedPage />
                  ) : (
                    <Page mode={mode} canReview={canReview} onModelSettings={navigation.settings} />
                  );
                return [path, detail]
                  .filter((route): route is string => Boolean(route))
                  .map((route) => <Route key={route} path={route} element={screen} />);
              })}
              <Route path="*" element={<Navigate to="/chat" replace />} />
            </Routes>
          </Suspense>
        </main>
      </div>
      <Dialog open={mobileOpen} onOpenChange={setMobileOpen}>
        <DialogContent className="town-dialog mobile-nav">
          <DialogHeader className="sr-only">
            <DialogTitle>农场导航</DialogTitle>
            <DialogDescription>切换页面或打开账号菜单</DialogDescription>
          </DialogHeader>
          <Navigation {...navigation} close={() => setMobileOpen(false)} />
        </DialogContent>
      </Dialog>
      <AccountDialog user={user} open={accountOpen} onClose={() => setAccountOpen(false)} />
      {settingsOpen && (
        <Suspense fallback={null}>
          <Settings onClose={() => setSettingsOpen(false)} mode={mode} setMode={setMode} />
        </Suspense>
      )}
    </div>
  );
}
