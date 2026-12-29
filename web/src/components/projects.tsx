"use client";
import { Card, CardContent } from "./ui/card";
import { toast } from "./ui/toast";
import { call, type Dataset, type Info, type Project } from "@/lib/browser-api";
import {
  ArrowRight,
  Database,
  Folder,
  FolderKanban,
  FileJson,
  FolderPlus,
  Gauge,
  GitCommitHorizontal,
  HardDrive,
  Layers,
  Plus,
  Search,
  SearchX,
  Server,
  type LucideIcon,
} from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { Empty, ErrorBox, Loading, listPage, usePage } from "./common";
import { CreateDatasetDialog } from "./create-dataset";
import { FeatureExplorer } from "./features";
import {
  NameDialog,
  Panel,
  PanelTitle,
  StatusBadge,
  short,
} from "./resource-shared";
import { Tag } from "./ui/tag";
import { Button, buttonVariants } from "./ui/button";
import { InputGroup, InputGroupAddon, InputGroupInput } from "./ui/input-group";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "./ui/table";
export function Projects({ info }: { info?: Info }) {
  const [refresh, setRefresh] = useState(0),
    [create, setCreate] = useState(false),
    [query, setQuery] = useState("");
  const [manage, setManage] = useState<{ item: Project; remove: boolean }>();
  const page = usePage<Project>(
    async (after) =>
      listPage(await call<Project[]>({ action: "projects", after, limit: 20 })),
    refresh,
  );
  const rows = page.rows.filter((p) =>
    p.name.toLowerCase().includes(query.toLowerCase()),
  );
  return (
    <>
      <div className="grid min-w-0 grid-cols-2 gap-3 xl:grid-cols-4">
        <Stat
          icon={FolderKanban}
          label="本页项目"
          value={page.busy ? "…" : String(page.rows.length)}
        />
        <Stat
          icon={GitCommitHorizontal}
          label="本页版本合计"
          value={
            page.busy
              ? "…"
              : String(
                  page.rows.reduce((sum, p) => sum + BigInt(p.head), BigInt(0)),
                )
          }
        />
        <Stat
          icon={HardDrive}
          label="存储后端"
          value={info ? info.backend.toUpperCase() : "…"}
          hint={info ? `存储格式 ${info.formatVersion}` : undefined}
        />
        <Stat
          icon={Server}
          label="服务版本"
          value={info ? info.version : "…"}
        />
      </div>
      <Panel
        toolbar={
          <>
            <PanelTitle title="项目列表" />
            <div className="toolbar-actions min-w-0">
              <InputGroup className="min-w-0 flex-1 sm:w-56">
                <InputGroupAddon>
                  <Search aria-hidden="true" />
                </InputGroupAddon>
                <InputGroupInput
                  aria-label="筛选本页项目"
                  placeholder="筛选本页项目…"
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                />
              </InputGroup>
              <Button onClick={() => setCreate(true)}>
                <Plus />
                创建项目
              </Button>
            </div>
          </>
        }
      >
        <ErrorBox message={page.error} />
        {page.busy ? (
          <Loading />
        ) : rows.length ? (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>项目名称</TableHead>
                <TableHead>发布状态</TableHead>
                <TableHead>最新版本</TableHead>
                <TableHead>项目标识</TableHead>
                <TableHead>我的角色</TableHead>
                <TableHead className="cell-actions">
                  <span className="sr-only">操作</span>
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((p) => (
                <TableRow key={p.id}>
                  <TableCell>
                    <Link
                      className="name-link"
                      href={`/datasets?project=${p.id}`}
                    >
                      <span className="row-icon" aria-hidden="true">
                        <Folder size={16} />
                      </span>
                      {p.name}
                    </Link>
                  </TableCell>
                  <TableCell>
                    <StatusBadge
                      value={p.head === "0" ? "unpublished" : "published"}
                    />
                  </TableCell>
                  <TableCell>
                    <Tag color="gray" numeric>
                      r{p.head}
                    </Tag>
                  </TableCell>
                  <TableCell className="mono muted" title={p.id}>
                    {short(p.id)}
                  </TableCell>
                  <TableCell>
                    <StatusBadge value={p.role} />
                  </TableCell>
                  <TableCell className="cell-actions">
                    {p.role === "owner" && (
                      <>
                        <Button
                          variant="ghost"
                          size="sm"
                          onClick={() => setManage({ item: p, remove: false })}
                        >
                          重命名
                        </Button>
                        <Button
                          variant="ghost"
                          tone="destructive"
                          size="sm"
                          onClick={() => setManage({ item: p, remove: true })}
                        >
                          删除
                        </Button>
                      </>
                    )}
                    <Link
                      aria-label={`打开 ${p.name}`}
                      href={`/datasets?project=${p.id}`}
                      className={buttonVariants({
                        variant: "ghost",
                        size: "sm",
                      })}
                    >
                      进入
                      <ArrowRight />
                    </Link>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        ) : (
          <Empty
            icon={query ? SearchX : FolderPlus}
            title={query ? "本页没有匹配的项目" : "创建你的第一个项目"}
          />
        )}
        {page.footer}
      </Panel>
      {manage && (
        <NameDialog
          title={manage.remove ? "删除项目" : "修改项目名称"}
          actionLabel={manage.remove ? "删除" : "保存"}
          initialName={manage.remove ? "" : manage.item.name}
          confirmName={manage.remove ? manage.item.name : undefined}
          description={
            manage.remove
              ? `删除「${manage.item.name}」及全部数据集、工作区和版本历史；已绑定的业务表保留。此操作不可撤销。`
              : undefined
          }
          close={() => setManage(undefined)}
          submit={async (name) => {
            await call(
              manage.remove
                ? {
                    action: "deleteProject",
                    project: manage.item.id,
                    confirmName: name,
                  }
                : { action: "renameProject", project: manage.item.id, name },
            );
            toast.add({
              type: "success",
              title: manage.remove ? "已删除" : "已保存",
              description: manage.remove ? manage.item.name : name,
            });
            setManage(undefined);
            setRefresh((n) => n + 1);
            page.reset();
          }}
        />
      )}
      {create && (
        <NameDialog
          title="创建项目"
          close={() => setCreate(false)}
          submit={async (name) => {
            await call({ action: "createProject", name });
            toast.add({
              type: "success",
              title: "已创建项目",
              description: name,
            });
            setCreate(false);
            setRefresh((n) => n + 1);
            page.reset();
          }}
        />
      )}
    </>
  );
}
function Stat({
  icon: Icon,
  label,
  value,
  hint,
}: {
  icon: LucideIcon;
  label: string;
  value: string;
  hint?: string;
}) {
  return (
    <Card size="sm">
      <CardContent>
        <dl className="grid min-w-0 gap-1">
          <dt className="flex items-center gap-2 text-muted-foreground">
            <Icon size={15} aria-hidden="true" />
            {label}
          </dt>
          <dd className="text-xl font-semibold wrap-anywhere tabular-nums">
            {value}
          </dd>
          {hint && <dd className="text-xs text-muted-foreground">{hint}</dd>}
        </dl>
      </CardContent>
    </Card>
  );
}
export function Datasets({
  project,
  writable,
  backend,
  projectChanged,
}: {
  backend?: string;
  project: Project;
  writable: boolean;
  projectChanged: () => void;
}) {
  const [selected, setSelected] = useState<Dataset>(),
    [create, setCreate] = useState(false),
    [refresh, setRefresh] = useState(0);
  const [initialWorkspace, setInitialWorkspace] = useState<string>();
  const [manage, setManage] = useState<{ item: Dataset; remove: boolean }>();
  const page = usePage<Dataset>(
    async (after) =>
      listPage(
        await call<Dataset[]>({
          action: "datasets",
          project: project.id,
          after,
          limit: 20,
        }),
      ),
    refresh,
  );
  if (selected)
    return (
      <FeatureExplorer
        key={selected.id}
        project={project}
        dataset={selected}
        initialWorkspace={initialWorkspace}
        projectChanged={projectChanged}
        writable={writable}
        back={() => {
          setSelected(undefined);
          setInitialWorkspace(undefined);
        }}
      />
    );
  return (
    <>
      <Panel
        toolbar={
          <>
            <PanelTitle title="项目数据集">
              <Tag color="gray" numeric>
                本页 {page.busy ? "…" : page.rows.length} 项
              </Tag>
            </PanelTitle>
            <Button disabled={!writable} onClick={() => setCreate(true)}>
              <Plus />
              创建数据集
            </Button>
          </>
        }
      >
        <ErrorBox message={page.error} />
        {page.busy ? (
          <Loading />
        ) : page.rows.length ? (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>数据集名称</TableHead>
                <TableHead>几何类型</TableHead>
                <TableHead>数据集标识</TableHead>
                <TableHead className="cell-actions">操作</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {page.rows.map((d) => (
                <TableRow key={d.id}>
                  <TableCell>
                    <Button
                      variant="link"
                      size="content"
                      className="name-link"
                      onClick={() => setSelected(d)}
                    >
                      <span className="row-icon is-data" aria-hidden="true">
                        <Database size={16} />
                      </span>
                      {d.name}
                    </Button>
                    {d.postgisTable && (
                      <p className="muted mono">
                        {d.postgisTable.schema}.{d.postgisTable.table}
                      </p>
                    )}
                  </TableCell>
                  <TableCell>
                    <Tag color="info">
                      {
                        { point: "点", line: "线", polygon: "面" }[
                          d.geometryType
                        ]
                      }
                    </Tag>{" "}
                    <Tag color="gray">
                      {d.coordinateDimension === 3 ? "三维" : "二维"}
                    </Tag>
                  </TableCell>
                  <TableCell className="mono muted">{d.id}</TableCell>
                  <TableCell className="cell-actions">
                    <Button
                      variant="ghost"
                      size="sm"
                      disabled={!writable}
                      onClick={() => setManage({ item: d, remove: false })}
                    >
                      重命名
                    </Button>
                    {project.role === "owner" && (
                      <Button
                        variant="ghost"
                        tone="destructive"
                        size="sm"
                        onClick={() => setManage({ item: d, remove: true })}
                      >
                        删除
                      </Button>
                    )}
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={() => setSelected(d)}
                    >
                      浏览要素
                      <ArrowRight />
                    </Button>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        ) : (
          <Empty icon={Layers} title="还没有数据集" />
        )}
        {page.footer}
      </Panel>
      {manage && (
        <NameDialog
          title={manage.remove ? "删除数据集" : "修改数据集名称"}
          actionLabel={manage.remove ? "删除" : "保存"}
          initialName={manage.remove ? "" : manage.item.name}
          confirmName={manage.remove ? manage.item.name : undefined}
          description={
            manage.remove
              ? manage.item.postgisTable
                ? `解除「${manage.item.name}」的绑定并清理 GeoLedger 版本记录，保留原业务表和当前数据。此操作不可撤销。`
                : `删除「${manage.item.name}」的要素、工作区变更和版本历史；保留其他数据集的记录，清理空记录。此操作不可撤销。`
              : undefined
          }
          close={() => setManage(undefined)}
          submit={async (name) => {
            await call(
              manage.remove
                ? {
                    action: "deleteDataset",
                    project: project.id,
                    dataset: manage.item.id,
                    confirmName: name,
                  }
                : {
                    action: "renameDataset",
                    project: project.id,
                    dataset: manage.item.id,
                    name,
                  },
            );
            toast.add({
              type: "success",
              title: manage.remove ? "已删除" : "已保存",
              description: manage.remove ? manage.item.name : name,
            });
            setManage(undefined);
            setRefresh((n) => n + 1);
            page.reset();
          }}
        />
      )}
      {create && (
        <CreateDatasetDialog
          project={project.id}
          backend={backend}
          close={() => {
            setCreate(false);
            setRefresh((n) => n + 1);
            page.reset();
          }}
          created={(dataset, workspace) => {
            projectChanged();
            setCreate(false);
            setRefresh((n) => n + 1);
            page.reset();
            setInitialWorkspace(workspace);
            if (workspace || dataset.postgisTable) setSelected(dataset);
          }}
        />
      )}
    </>
  );
}
const bytes = (n: number) =>
  n >= 1024 * 1024
    ? `${(n / 1024 / 1024).toLocaleString("zh-CN", { maximumFractionDigits: 1 })} MiB`
    : `${(n / 1024).toLocaleString("zh-CN", { maximumFractionDigits: 1 })} KiB`;
export function ServiceInfo({ info }: { info?: Info }) {
  if (!info) return <Loading rows={3} />;
  return (
    <div className="grid gap-3 sm:grid-cols-2">
      <Stat icon={Server} label="服务版本" value={info.version} />
      <Stat
        icon={HardDrive}
        label="存储后端"
        value={info.backend.toUpperCase()}
        hint={`存储格式 ${info.formatVersion}`}
      />
      <Stat
        icon={FileJson}
        label="单要素上限"
        value={
          info.maxFeatureBytes === 0 ? "不限制" : bytes(info.maxFeatureBytes)
        }
        hint={
          info.maxFeatureBytes === 0
            ? "不设独立字节上限"
            : `${info.maxFeatureBytes.toLocaleString()} bytes`
        }
      />
      <Stat
        icon={Gauge}
        label="单次请求上限"
        value={
          info.maxRequestBytes === 0 ? "不限制" : bytes(info.maxRequestBytes)
        }
        hint={
          info.maxRequestBytes === 0
            ? "支持大数据传输"
            : `${info.maxRequestBytes.toLocaleString()} bytes`
        }
      />
    </div>
  );
}
