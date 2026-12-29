"use client";
import {
  call,
  type Changes,
  type Commit,
  type HistoryPage,
  type Project,
  type Workspace,
} from "@/lib/browser-api";
import {
  ArrowDownToLine,
  CircleCheck,
  FileSearch,
  History,
} from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";
import { ButtonGroup } from "./ui/button-group";
import { Tag } from "./ui/tag";
import { toast } from "./ui/toast";
import {
  CopyButton,
  Empty,
  ErrorBox,
  Loading,
  Modal,
  Notice,
  RelativeTime,
  usePage,
} from "./common";
import { Panel, PanelTitle, short, useAction } from "./resource-shared";
import { Badge } from "./ui/badge";
import { Button, buttonVariants } from "./ui/button";
import {
  Table,
  TableCaption,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "./ui/table";
import { ChangeSummary } from "./change-summary";
import { Inspector } from "./workspaces";
export function HistoryPanel({
  project,
  writable,
}: {
  project: Project;
  writable: boolean;
}) {
  const [inspect, setInspect] = useState<Commit>(),
    [restore, setRestore] = useState<Commit>(),
    [created, setCreated] = useState<Workspace>();
  const [linkedError, setLinkedError] = useState("");
  const [linkedRetry, setLinkedRetry] = useState(0);
  const task = useAction();
  const router = useRouter();
  const params = useSearchParams();
  const linked = params.get("revision");
  // `?revision=N` (from the publish dialog) opens that version directly.
  useEffect(() => {
    setLinkedError("");
    if (!linked || !/^[0-9]+$/.test(linked)) return;
    setInspect(undefined);
    const controller = new AbortController();
    call<HistoryPage>(
      {
        action: "history",
        project: project.id,
        after: String(BigInt(linked) - 1n),
        limit: 1,
      },
      controller.signal,
    )
      .then(({ commits }) => {
        if (controller.signal.aborted) return;
        const commit = commits[0];
        if (commit?.revision !== linked) throw new Error("找不到该版本。");
        setInspect((selected) => selected ?? commit);
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted) return;
        const message = error instanceof Error ? error.message : "请重试。";
        setLinkedError(`版本 r${linked} 加载失败。${message}`);
      });
    return () => controller.abort();
  }, [linked, linkedRetry, project.id]);
  const closeInspect = () => {
    setInspect(undefined);
    if (linked) {
      const next = new URLSearchParams(params.toString());
      next.delete("revision");
      router.replace(`/history?${next}`);
    }
  };
  const page = usePage<Commit>(async (after) => {
    const result = await call<HistoryPage>({
      action: "history",
      project: project.id,
      after: after || "0",
      limit: 20,
    });
    return {
      rows: result.commits,
      next: result.nextAfter,
    };
  }, 0);
  return (
    <>
      <Panel
        toolbar={
          <>
            <PanelTitle title="已发布版本" />
          </>
        }
      >
        <ErrorBox message={page.error} />
        <ErrorBox
          message={linkedError}
          retry={() => setLinkedRetry((attempt) => attempt + 1)}
        />
        {page.busy ? (
          <Loading />
        ) : page.rows.length ? (
          <Table aria-label="版本历史">
            <TableCaption className="sr-only">
              版本历史与数据集变更
            </TableCaption>
            <TableHeader>
              <TableRow>
                <TableHead>版本</TableHead>
                <TableHead>说明</TableHead>
                <TableHead>发布者</TableHead>
                <TableHead>发布时间</TableHead>
                <TableHead>数据集 / 要素变更</TableHead>
                <TableHead className="text-end">操作</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {page.rows.map((c) => (
                <TableRow key={c.revision}>
                  <TableCell>
                    <span className="inline-flex items-center gap-1.5 font-mono">
                      <Tag numeric color="gray">
                        r{c.revision}
                      </Tag>
                      {c.revision === project.head && <Badge>HEAD</Badge>}
                    </span>
                  </TableCell>
                  <TableCell className="min-w-32 max-w-72 whitespace-normal wrap-anywhere">
                    {c.message}
                  </TableCell>
                  <TableCell>
                    <span className="inline-flex items-center gap-2">
                      <span
                        className="grid size-5 place-items-center rounded-sm bg-muted text-xs font-medium text-muted-foreground"
                        aria-hidden="true"
                      >
                        {c.subject.slice(0, 1).toUpperCase()}
                      </span>
                      {c.subject}
                    </span>
                  </TableCell>
                  <TableCell>
                    <RelativeTime value={c.createdAt} />
                  </TableCell>
                  <TableCell>
                    <ChangeSummary
                      project={project.id}
                      revision={c.revision}
                      compact
                    />
                  </TableCell>
                  <TableCell className="text-end">
                    <ButtonGroup aria-label="版本操作" className="ml-auto">
                      <Button
                        variant="ghost"
                        size="sm"
                        onClick={() => setInspect(c)}
                      >
                        <FileSearch />
                        详情
                      </Button>
                      <Button
                        variant="ghost"
                        size="sm"
                        disabled={!writable}
                        onClick={() => {
                          setCreated(undefined);
                          setRestore(c);
                        }}
                      >
                        <ArrowDownToLine />
                        撤销
                      </Button>
                    </ButtonGroup>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        ) : (
          <Empty icon={History} title="还没有发布记录" />
        )}
        {page.footer}
      </Panel>
      {inspect && (
        <Inspector
          key={inspect.revision}
          project={project.id}
          title={`版本 r${inspect.revision}`}
          description={inspect.message}
          meta={
            <>
              <Badge variant="outline" className="max-w-full">
                {inspect.subject}
              </Badge>
              <Badge variant="outline" className="max-w-full">
                <RelativeTime value={inspect.createdAt} plain />
              </Badge>
              <Badge variant="outline" className="max-w-full">
                <span className="font-mono">
                  {short(inspect.sourceWorkspace)}
                </span>
                <CopyButton
                  value={inspect.sourceWorkspace}
                  label="复制来源工作区"
                />
              </Badge>
            </>
          }
          summary={
            <ChangeSummary project={project.id} revision={inspect.revision} />
          }
          close={closeInspect}
          load={async (after) => {
            const r = await call<Changes>({
              action: "commit",
              project: project.id,
              revision: inspect.revision,
              after,
              limit: 50,
            });
            return {
              rows: r.changes,
              next: r.nextAfter,
            };
          }}
        />
      )}
      {restore && (
        <Modal
          title={`撤销版本 r${restore.revision} 的更改`}
          description={restore.message}
          size="sm"
          busy={task.busy}
          close={() => setRestore(undefined)}
          footer={
            created ? (
              <>
                <Button variant="outline" onClick={() => setRestore(undefined)}>
                  关闭
                </Button>
                <Link
                  href={`/workspaces?project=${project.id}`}
                  className={buttonVariants()}
                >
                  前往工作区查看
                </Link>
              </>
            ) : (
              <>
                <Button
                  variant="outline"
                  disabled={task.busy}
                  onClick={() => setRestore(undefined)}
                >
                  取消
                </Button>
                <Button
                  disabled={task.busy}
                  onClick={() =>
                    task.run(async () => {
                      const workspace = await call<Workspace>({
                        action: "restore",
                        project: project.id,
                        revision: restore.revision,
                      });
                      setCreated(workspace);
                      toast.add({
                        type: "success",
                        title: "已创建撤销工作区",
                        description: workspace.id,
                      });
                    })
                  }
                >
                  创建撤销工作区
                </Button>
              </>
            )
          }
        >
          {created ? (
            <Notice tone="success" icon={<CircleCheck aria-hidden="true" />}>
              <span>
                工作区已创建：<span className="font-mono">{created.id}</span>
              </span>
              <CopyButton value={created.id} label="复制标识" />
            </Notice>
          ) : (
            <>
              <ChangeSummary project={project.id} revision={restore.revision} />
              <ErrorBox message={task.error} />
            </>
          )}
        </Modal>
      )}
    </>
  );
}
