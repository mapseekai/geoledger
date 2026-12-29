"use client";
import { Card } from "./ui/card";

import { call, send, type Info, type Project } from "@/lib/browser-api";
import {
  ArrowRight,
  ChevronsUpDown,
  Database,
  FolderOpen,
  GitBranch,
  History,
  LayoutGrid,
  LogOut,
  Server,
  Shield,
  Terminal,
  UserRound,
  X,
  type LucideIcon,
} from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";
import { Access, AuditPanel } from "./access-audit";
import { AccountPanel } from "./account";
import type { User } from "@/lib/auth-model";
import { Brand } from "./brand";
import { MapConfigProvider } from "./map-config";
import type { RasterBasemap } from "@/lib/basemap";
import { currentProjectKey, resolveProject } from "@/lib/project-context";
import { Empty, ErrorBox, Loading, Tip } from "./common";
import { HistoryPanel } from "./history";
import { Datasets, Projects, ServiceInfo } from "./projects";
import { StatusBadge, useAction } from "./resource-shared";

import { Button, buttonVariants } from "./ui/button";
import { SheetClose } from "./ui/sheet";
import {
  Sidebar,
  SidebarContent,
  SidebarFooter,
  SidebarGroup,
  SidebarGroupLabel,
  SidebarHeader,
  SidebarInset,
  SidebarMenu,
  SidebarMenuButton,
  SidebarMenuItem,
  SidebarProvider,
  SidebarTrigger,
  useSidebar,
} from "./ui/sidebar";
import {
  Breadcrumb,
  BreadcrumbItem,
  BreadcrumbLink,
  BreadcrumbList,
  BreadcrumbPage,
  BreadcrumbSeparator,
} from "./ui/breadcrumb";
import { ProjectStatus } from "./project-status";
import { Workspaces } from "./workspaces";
type Section = {
  id: string;
  title: string;
  icon: LucideIcon;
  scoped: boolean;
};
const sections: Section[] = [
  { id: "project-status", title: "项目状态", icon: FolderOpen, scoped: true },
  { id: "api-keys", title: "API Key", icon: Shield, scoped: false },
  { id: "users", title: "用户管理", icon: UserRound, scoped: false },
  { id: "profile", title: "个人资料", icon: UserRound, scoped: false },
  { id: "password", title: "修改密码", icon: Shield, scoped: false },
  {
    id: "projects",
    title: "项目",
    icon: LayoutGrid,
    scoped: false,
  },
  {
    id: "datasets",
    title: "数据集",
    icon: Database,
    scoped: true,
  },
  {
    id: "workspaces",
    title: "工作区",
    icon: GitBranch,
    scoped: true,
  },
  {
    id: "history",
    title: "版本历史",
    icon: History,
    scoped: true,
  },
  {
    id: "access",
    title: "访问权限",
    icon: Shield,
    scoped: true,
  },
  {
    id: "audit",
    title: "审计日志",
    icon: Terminal,
    scoped: true,
  },
  {
    id: "service",
    title: "服务信息",
    icon: Server,
    scoped: false,
  },
];
const groups = [
  { label: "数据管理", ids: ["projects", "datasets", "workspaces", "history"] },
  {
    label: "系统管理",
    ids: [
      "access",
      "api-keys",
      "users",
      "profile",
      "password",
      "project-status",
      "audit",
      "service",
    ],
  },
];
export function Console(props: ConsoleProps) {
  return (
    <SidebarProvider>
      <ConsoleWorkspace {...props} />
    </SidebarProvider>
  );
}
type ConsoleProps = {
  section: string;
  user: User;
  projectId?: string;
  basemap?: RasterBasemap;
};
function ConsoleWorkspace({ section, user, projectId, basemap }: ConsoleProps) {
  const { isMobile, setOpenMobile, state } = useSidebar();
  const router = useRouter();
  const searchParams = useSearchParams();
  const query = searchParams.toString();
  const navigationQuery = query ? `?${query}` : "";
  const [info, setInfo] = useState<Info>();
  const [project, setProject] = useState<Project>();
  const [projectRefresh, setProjectRefresh] = useState(0);
  const refreshProject = () => setProjectRefresh((n) => n + 1);
  const [error, setError] = useState("");
  const [resolved, setResolved] = useState(false);
  const logout = useAction();
  const meta = sections.find((s) => s.id === section)!;
  useEffect(() => {
    if (user.must_change_password) return;
    let active = true;
    const replaceProject = (id: string) => {
      const next = new URLSearchParams(query);
      next.set("project", id);
      router.replace(`/${section}?${next}`);
    };
    const loadProject = async () => {
      const result = await resolveProject({
        explicit: projectId,
        remembered: sessionStorage.getItem(currentProjectKey),
        getProject: (id) => call<Project>({ action: "project", project: id }),
        listProjectIds: async () =>
          (await call<Project[]>({ action: "projects", limit: 1 })).map(
            (project) => project.id,
          ),
      });
      if (!active) return;
      if (result.forgotRemembered) sessionStorage.removeItem(currentProjectKey);
      if (!result.project) {
        setResolved(true);
        return;
      }
      sessionStorage.setItem(currentProjectKey, result.project.id);
      if (result.source === "explicit" || !meta.scoped)
        setProject(result.project);
      else replaceProject(result.project.id);
    };
    void call<Info>({ action: "info" })
      .then((i) => active && setInfo(i))
      .catch((e) => active && setError(e.message));
    void loadProject().catch((e) => active && setError(e.message));
    return () => {
      active = false;
    };
  }, [
    projectId,
    projectRefresh,
    query,
    router,
    section,
    meta.scoped,
    user.must_change_password,
  ]);
  const writable = project?.role === "owner" || project?.role === "editor";
  const statusText = info
    ? `${info.backend.toUpperCase()} · 已连接`
    : error
      ? "服务连接失败"
      : "正在连接服务";
  const projectsHref = `/projects${navigationQuery}`;
  const closeMobile = () => setOpenMobile(false);
  return (
    <>
      <Sidebar>
        <SidebarHeader>
          <div data-layout="rail-brand">
            <Link
              href={user.must_change_password ? "/password" : projectsHref}
              onClick={closeMobile}
            >
              <Brand caption="管理控制台" />
            </Link>
            {isMobile && (
              <SheetClose
                render={
                  <Button
                    variant="ghost"
                    size="icon-sm"
                    aria-label="关闭导航"
                  />
                }
              >
                <X />
              </SheetClose>
            )}
          </div>
        </SidebarHeader>
        <SidebarContent>
          <nav aria-label="主导航">
            {groups.map(({ label, ids }) => {
              const items = ids.filter(
                (id) =>
                  (id !== "users" || user.is_admin) &&
                  (!user.must_change_password || id === "password"),
              );
              if (!items.length) return null;
              return (
                <SidebarGroup key={label}>
                  <SidebarGroupLabel>{label}</SidebarGroupLabel>
                  <SidebarMenu>
                    {items.map((id) => {
                      const item = sections.find((s) => s.id === id)!;
                      const active = section === id;
                      return (
                        <SidebarMenuItem key={id}>
                          <SidebarMenuButton
                            isActive={active}
                            render={
                              <Link
                                href={`/${id}${navigationQuery}`}
                                aria-current={active ? "page" : undefined}
                                onClick={closeMobile}
                              />
                            }
                          >
                            <item.icon aria-hidden="true" />
                            <span>{item.title}</span>
                          </SidebarMenuButton>
                        </SidebarMenuItem>
                      );
                    })}
                  </SidebarMenu>
                </SidebarGroup>
              );
            })}
          </nav>
        </SidebarContent>
        <SidebarFooter>
          <div data-layout="rail-service">
            <span
              data-layout="service-light"
              data-status={info ? "online" : error ? "offline" : "pending"}
              aria-hidden="true"
            />
            <span>{statusText}</span>
            {info && <small>v{info.version}</small>}
          </div>
          <div data-layout="rail-account">
            <UserRound size={16} aria-hidden="true" />
            <strong>{user.display_name || user.username}</strong>
            <Tip label="退出登录" side="top">
              <Button
                variant="ghost"
                size="icon-sm"
                aria-label="退出登录"
                disabled={logout.busy}
                onClick={() =>
                  logout.run(async () => {
                    await send("/api/session", "DELETE");
                    sessionStorage.removeItem("gl.publication");
                    sessionStorage.removeItem(currentProjectKey);
                    router.replace("/login");
                    router.refresh();
                  })
                }
              >
                <LogOut />
              </Button>
            </Tip>
          </div>
          <ErrorBox message={logout.error} />
        </SidebarFooter>
      </Sidebar>
      <SidebarInset className="min-w-0">
        <header data-layout="console-bar">
          <SidebarTrigger
            aria-label={
              isMobile || state === "collapsed" ? "打开导航" : "折叠导航"
            }
          />
          <Breadcrumb aria-label="面包屑">
            <BreadcrumbList>
              <BreadcrumbItem>
                <BreadcrumbLink
                  render={
                    <Link
                      href={
                        user.must_change_password ? "/password" : projectsHref
                      }
                    />
                  }
                >
                  控制台
                </BreadcrumbLink>
              </BreadcrumbItem>
              <BreadcrumbSeparator />
              <BreadcrumbItem>
                <h1>
                  <BreadcrumbPage>{meta.title}</BreadcrumbPage>
                </h1>
              </BreadcrumbItem>
            </BreadcrumbList>
          </Breadcrumb>
          {!user.must_change_password && (
            <div className="context-card" aria-label="当前项目">
              <Tip label="切换项目">
                <Link
                  href={projectsHref}
                  aria-label={`切换项目，当前项目为${project?.name ?? "所有项目"}`}
                  title={project?.name}
                  className={buttonVariants({ variant: "field" })}
                >
                  <FolderOpen />
                  <span className="truncate">
                    {project?.name ?? "所有项目"}
                  </span>
                  <ChevronsUpDown />
                </Link>
              </Tip>
              {project && (
                <dl className="context-stats">
                  <div>
                    <dt className="sr-only">最新版本</dt>
                    <dd className="mono">r{project.head}</dd>
                  </div>
                  <div>
                    <dt className="sr-only">我的角色</dt>
                    <dd>
                      <StatusBadge value={project.role} />
                    </dd>
                  </div>
                </dl>
              )}
            </div>
          )}
        </header>
        <div className="main-content">
          <ErrorBox message={error} />
          {section === "projects" ? (
            <Projects info={info} />
          ) : ["api-keys", "users", "profile", "password"].includes(section) ? (
            <AccountPanel section={section} user={user} />
          ) : section === "service" ? (
            !error && <ServiceInfo info={info} />
          ) : projectId === undefined && resolved ? (
            <Card className="panel">
              <Empty icon={FolderOpen} title="先选择一个项目">
                <Link href={`/projects${navigationQuery}`}>
                  前往项目列表 <ArrowRight className="inline size-4" />
                </Link>
              </Empty>
            </Card>
          ) : !project ? (
            !error && <Loading />
          ) : (
            <>
              {section === "datasets" && (
                <MapConfigProvider value={basemap}>
                  <Datasets
                    project={project}
                    writable={writable}
                    backend={info?.backend}
                    projectChanged={refreshProject}
                  />
                </MapConfigProvider>
              )}
              {section === "workspaces" && (
                <Workspaces
                  project={project}
                  writable={writable}
                  projectChanged={refreshProject}
                />
              )}
              {section === "history" && (
                <HistoryPanel project={project} writable={writable} />
              )}
              {section === "access" && <Access project={project} />}
              {section === "project-status" && (
                <ProjectStatus key={project.id} project={project} />
              )}
              {section === "audit" && <AuditPanel project={project} />}
            </>
          )}
        </div>
      </SidebarInset>
    </>
  );
}
