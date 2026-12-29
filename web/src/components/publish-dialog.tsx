"use client";
import { Field, FieldLabel } from "./ui/field";
import {
  ApiError,
  call,
  type Changes,
  type Conflicts,
  type Project,
  type Workspace,
} from "@/lib/browser-api";
import {
  hasFeatureChanges,
  isEmptySummary,
  type ChangeSummary,
} from "@/lib/change-summary";
import { count } from "@/lib/format";
import {
  publication,
  readPublication,
  releasePublication,
  reviewedVersion,
} from "@/lib/publication";
import {
  ArrowRight,
  Check,
  ChevronRight,
  ExternalLink,
  GitMerge,
  RefreshCw,
  TriangleAlert,
  Upload,
} from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { toast } from "./ui/toast";
import { ChangeList } from "./change-list";
import { SchemaChangeSummary } from "./change-summary";
import {
  CopyButton,
  DiffStat,
  ErrorBox,
  FooterStart,
  Modal,
  Notice,
} from "./common";
import { Resolution } from "./conflict-resolution";
import { short, useAction } from "./resource-shared";
import { Tag } from "./ui/tag";
import { Badge } from "./ui/badge";
import { Button, buttonVariants } from "./ui/button";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "./ui/collapsible";
import { Skeleton } from "./ui/skeleton";
import { Textarea } from "./ui/textarea";

type Preflight = {
  workspace?: Workspace;
  head?: string;
  summary?: ChangeSummary;
  conflicts?: number;
  reviewed?: string;
  hasDraftRows?: boolean;
};

export function PublishDialog({
  project,
  workspace,
  version,
  close,
  complete,
}: {
  project: string;
  workspace: string;
  version: string;
  close: () => void;
  complete: () => void;
}) {
  const [pending, setPending] = useState(() =>
    readPublication(sessionStorage.getItem("gl.publication")),
  );
  const [message, setMessage] = useState(pending?.message ?? "");
  const [result, setResult] = useState<{
    revision: string;
    changes?: string;
  }>();
  const [info, setInfo] = useState<Preflight>();
  const [checking, setChecking] = useState(true);
  const [recheck, setRecheck] = useState(0);
  const [resolving, setResolving] = useState(false);
  const [listOpen, setListOpen] = useState(false);
  const task = useAction();
  const matches =
    !pending ||
    (pending.project === project && pending.workspace === workspace);

  // Pending publications retry the recorded intent independently of this check.
  const preflight = useCallback(async (): Promise<Preflight> => {
    setChecking(true);
    const settle = <T,>(promise: Promise<T>) => promise.catch(() => undefined);
    const [ws, proj, summary] = await Promise.all([
      settle(call<Workspace>({ action: "workspace", project, workspace })),
      settle(call<Project>({ action: "project", project })),
      settle(
        call<ChangeSummary>({ action: "workspaceSummary", project, workspace }),
      ),
    ]);
    const [conflicts, diff] =
      ws?.status === "open"
        ? await Promise.all([
            settle(
              call<Conflicts>({
                action: "conflicts",
                project,
                workspace,
                limit: 1,
              }),
            ),
            // A resolution can leave both baseline sides empty and still delete from HEAD.
            summary && !hasFeatureChanges(summary.total)
              ? settle(
                  call<Changes>({
                    action: "diff",
                    project,
                    workspace,
                    limit: 1,
                  }),
                )
              : undefined,
          ])
        : [undefined, undefined];
    return {
      reviewed: reviewedVersion(ws, summary?.version, conflicts?.version),
      workspace: ws,
      head: conflicts?.head ?? proj?.head,
      summary,
      conflicts: conflicts ? Number(conflicts.total) : undefined,
      hasDraftRows:
        diff &&
        summary?.version !== undefined &&
        diff.version === summary.version
          ? diff.changes.length > 0
          : undefined,
    };
  }, [project, workspace]);
  useEffect(() => {
    let active = true;
    const finish = (review?: Preflight) => {
      if (active) {
        setInfo(review);
        setChecking(false);
      }
    };
    void preflight().then(finish, () => finish());
    return () => {
      active = false;
    };
  }, [preflight, recheck]);
  const refresh = () => {
    setChecking(true);
    setRecheck((n) => n + 1);
  };

  const total = info?.summary?.total;
  const zeroSummary = isEmptySummary(info?.summary);
  const empty = zeroSummary && info?.hasDraftRows === false;
  const needsDraftCheck = zeroSummary && info?.hasDraftRows === undefined;
  const featureChanges =
    hasFeatureChanges(total) || info?.hasDraftRows === true;
  const conflicts = info?.conflicts ?? 0;
  const reviewed = checking ? undefined : info?.reviewed;
  const blocked =
    !pending && (!reviewed || conflicts > 0 || empty || needsDraftCheck);
  const base = info?.workspace?.baseRevision;
  const head = info?.head;
  const target = head !== undefined ? `r${BigInt(head) + 1n}` : undefined;
  const behind =
    base !== undefined && head !== undefined && BigInt(head) > BigInt(base);

  const submit = () =>
    task.run(async () => {
      const intent =
        pending ??
        (reviewed
          ? publication(project, workspace, reviewed, message.trim())
          : undefined);
      if (!intent) return;
      // Persist before sending: an interrupted response can only retry this immutable request.
      sessionStorage.setItem("gl.publication", JSON.stringify(intent));
      setPending(intent);
      try {
        const response = await call<{ revision: string; changes?: string }>(
          intent,
        );
        sessionStorage.removeItem("gl.publication");
        setPending(undefined);
        setResult(response);
        toast.add({ type: "success", title: `已发布 r${response.revision}` });
        complete();
      } catch (error) {
        if (
          error instanceof ApiError &&
          releasePublication(
            error.status,
            error.uncertain,
            !!pending,
            error.code,
          )
        ) {
          sessionStorage.removeItem("gl.publication");
          setPending(undefined);
        }
        if (error instanceof ApiError && error.status === 409) refresh();
        throw error;
      }
    });

  if (result)
    return (
      <Modal
        title="发布完成"
        size="sm"
        close={close}
        footer={
          <>
            <Link
              href={`/history?project=${encodeURIComponent(project)}&revision=${result.revision}`}
              onClick={close}
              className={buttonVariants({ variant: "outline" })}
            >
              <ExternalLink />
              查看版本
            </Link>
            <Button onClick={close} autoFocus>
              完成
            </Button>
          </>
        }
      >
        <div className="flex flex-col items-center gap-2 py-4 text-center">
          <Check className="size-8 text-success" />
          <h3 className="text-base font-semibold">
            版本 r{result.revision} 已发布
          </h3>
          <div className="publish-success-meta">
            <Tag numeric color="gray">
              r{result.revision}
            </Tag>
            <CopyButton value={`r${result.revision}`} label="复制版本号" />
            {result.changes !== undefined && (
              <span className="text-muted-foreground">
                {count(result.changes)} 个要素
              </span>
            )}
          </div>
        </div>
      </Modal>
    );

  return (
    <>
      <Modal
        title="发布到新版本"
        size="lg"
        busy={task.busy}
        close={close}
        meta={
          <Badge variant="outline" className="max-w-full">
            <span className="font-mono">{short(workspace)}</span>
          </Badge>
        }
        footer={
          <>
            <FooterStart>
              {checking && !pending ? (
                <span className="inline-flex items-center gap-1 text-muted-foreground">
                  <RefreshCw className="animate-spin" aria-hidden="true" />
                  检查中
                </span>
              ) : conflicts > 0 && !pending ? (
                <span className="inline-flex items-center gap-1 text-warning">
                  <TriangleAlert aria-hidden="true" />
                  {count(conflicts)} 个冲突
                </span>
              ) : null}
            </FooterStart>
            <Button
              type="button"
              variant="outline"
              disabled={task.busy}
              onClick={close}
            >
              关闭
            </Button>
            <Button
              type="submit"
              form="publish-form"
              disabled={task.busy || !matches || !message.trim() || blocked}
            >
              {task.busy ? <RefreshCw className="animate-spin" /> : <Upload />}
              {task.busy ? "正在发布…" : pending ? "重试原发布" : "确认发布"}
            </Button>
          </>
        }
      >
        <form
          id="publish-form"
          className="dialog-stack"
          onSubmit={(e) => {
            e.preventDefault();
            if (!task.busy && matches && message.trim() && !blocked) submit();
          }}
        >
          <div className="rev-summary">
            <div className="rev-flow">
              <span className="rev-node">
                <span className="rev-label">工作区</span>
                <Tag numeric color="gray">
                  v{info?.workspace?.version ?? version}
                </Tag>
                {base !== undefined && (
                  <span className="text-muted-foreground">基于 r{base}</span>
                )}
              </span>
              <ArrowRight aria-hidden="true" />
              <span className="rev-node">
                <span className="rev-label">发布为</span>
                {target ? (
                  <Badge>{target}</Badge>
                ) : (
                  <Skeleton className="h-5 w-10" />
                )}
              </span>
              {behind && !pending && conflicts === 0 && (
                <Badge variant="secondary">
                  <GitMerge aria-hidden="true" />
                  合并 r{(BigInt(base!) + 1n).toString()}
                  {BigInt(head!) > BigInt(base!) + 1n ? `–r${head}` : ""}
                </Badge>
              )}
            </div>
            {total ? (
              <DiffStat
                added={total.added}
                modified={total.modified}
                deleted={total.deleted}
              />
            ) : checking ? (
              <Skeleton className="h-5 w-28" />
            ) : null}
          </div>
          {conflicts > 0 && !pending && (
            <Notice
              tone="warning"
              icon={<TriangleAlert aria-hidden="true" />}
              action={
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={() => setResolving(true)}
                >
                  <GitMerge />
                  解决冲突
                </Button>
              }
            >
              {count(conflicts)} 个要素与 r{head} 冲突
            </Notice>
          )}
          {empty && !pending && (
            <Notice tone="muted">没有待发布的要素或字段变更</Notice>
          )}
          {(needsDraftCheck || !reviewed) && !pending && !checking && (
            <ErrorBox
              message="无法确认工作区变更或版本已变化，请重新检查。"
              retry={refresh}
            />
          )}
          {info?.summary && info.summary.datasets.length > 0 && (
            <ul className="dataset-stats" aria-label="按数据集统计要素变更">
              {info.summary.datasets.map((row) => (
                <li key={row.id}>
                  <span title={row.id}>{row.name}</span>
                  <DiffStat
                    added={row.added}
                    modified={row.modified}
                    deleted={row.deleted}
                  />
                </li>
              ))}
            </ul>
          )}
          <SchemaChangeSummary changes={info?.summary?.schemaChanges ?? []} />
          {featureChanges && (
            <Collapsible open={listOpen} onOpenChange={setListOpen}>
              <CollapsibleTrigger
                render={
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    className="self-start"
                  />
                }
              >
                <ChevronRight className="change-chevron" />
                变更明细
              </CollapsibleTrigger>
              <CollapsibleContent>
                {listOpen && (pending || reviewed) && (
                  <ChangeList
                    project={project}
                    beforeLabel="基线"
                    afterLabel="工作区"
                    reloadKey={recheck}
                    load={async (after) => {
                      const r = await call<Changes>({
                        action: "diff",
                        project,
                        workspace,
                        after,
                        limit: 50,
                      });
                      if (!pending && r.version !== reviewed) {
                        setInfo((prev) =>
                          prev?.reviewed === reviewed
                            ? { ...prev, reviewed: undefined }
                            : prev,
                        );
                        throw new Error("工作区版本已变化，请重新检查。");
                      }
                      return {
                        rows: r.changes,
                        next:
                          r.changes.length === 50
                            ? r.changes.at(-1)!.cursor
                            : undefined,
                      };
                    }}
                  />
                )}
              </CollapsibleContent>
            </Collapsible>
          )}
          <Field>
            <FieldLabel required htmlFor="publish-message">
              版本说明
            </FieldLabel>
            <Textarea
              id="publish-message"
              required
              maxLength={2048}
              rows={3}
              value={message}
              readOnly={!!pending}
              autoFocus={!pending}
              onChange={(e) => setMessage(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
                  e.preventDefault();
                  e.currentTarget.form?.requestSubmit();
                }
              }}
              placeholder="例如：更新道路边界与分类"
            />
          </Field>
          {pending && (
            <Notice tone="warning" icon={<TriangleAlert aria-hidden="true" />}>
              {matches
                ? "待确认的发布请求，重试将沿用原内容与请求标识"
                : `请先在工作区 ${short(pending.workspace)} 确认上一笔发布`}
            </Notice>
          )}
          <ErrorBox message={task.error} />
        </form>
      </Modal>
      {resolving && info?.workspace && (
        <Resolution
          project={project}
          workspace={info.workspace}
          mode="resolve"
          close={() => {
            setResolving(false);
            refresh();
          }}
          complete={() => {
            setResolving(false);
            refresh();
          }}
        />
      )}
    </>
  );
}
