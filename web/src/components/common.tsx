"use client";
import {
  Empty as EmptyRoot,
  EmptyHeader,
  EmptyMedia,
  EmptyTitle,
  EmptyDescription,
  EmptyContent,
} from "./ui/empty";
import { count, fullTime, relativeTime } from "@/lib/format";
import { cn } from "@/lib/utils";
import {
  ArrowLeft,
  ArrowRight,
  CircleAlert,
  Inbox,
  RefreshCw,
  type LucideIcon,
} from "lucide-react";
import {
  useEffect,
  useRef,
  useState,
  type ComponentProps,
  type ReactElement,
  type ReactNode,
} from "react";
import { toast } from "./ui/toast";
import { Alert, AlertAction, AlertDescription } from "./ui/alert";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "./ui/alert-dialog";
import { Button } from "./ui/button";
import { CopyButton as CopyControl } from "./ui/copy-button";
import { IconButton } from "./ui/icon-button";
import { Spinner } from "./ui/spinner";
import { ButtonGroup } from "./ui/button-group";
import {
  Dialog,
  DialogContent,
  DialogBody,
  DialogFooter,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "./ui/dialog";

import { Skeleton } from "./ui/skeleton";
import { Tooltip, TooltipContent, TooltipTrigger } from "./ui/tooltip";
export function Empty({
  title = "这里还没有内容",
  icon: Icon = Inbox,
  children,
  action,
}: {
  title?: string;
  icon?: LucideIcon;
  children?: ReactNode;
  action?: ReactNode;
}) {
  return (
    <EmptyRoot>
      <EmptyHeader>
        <EmptyMedia variant="icon">
          <Icon />
        </EmptyMedia>
        <EmptyTitle>{title}</EmptyTitle>
        {children && <EmptyDescription>{children}</EmptyDescription>}
      </EmptyHeader>
      {action && <EmptyContent>{action}</EmptyContent>}
    </EmptyRoot>
  );
}
export function Loading({ rows = 5 }: { rows?: number }) {
  return (
    <div className="loading" role="status" aria-label="正在加载">
      {Array.from({ length: rows }, (_, i) => (
        <div className="loading-row" key={i}>
          <Skeleton className="loading-avatar" />
          <Skeleton className="loading-line" />
          <Skeleton className="loading-line is-short" />
        </div>
      ))}
    </div>
  );
}
export function ErrorBox({
  message,
  retry,
}: {
  message: string;
  retry?: () => void;
}) {
  return message ? (
    <Alert variant="destructive" className="alert">
      <CircleAlert aria-hidden="true" />
      <AlertDescription>{message}</AlertDescription>
      {retry && (
        <AlertAction>
          <Button variant="outline" size="xs" onClick={retry}>
            <RefreshCw />
            重试
          </Button>
        </AlertAction>
      )}
    </Alert>
  ) : null;
}
/** Non-error feedback; uses the Alert surface without the alert role. */
export function Notice({
  tone,
  icon,
  role,
  action,
  children,
}: {
  tone?: "success" | "warning" | "muted";
  icon?: ReactNode;
  role?: "status";
  action?: ReactNode;
  children: ReactNode;
}) {
  return (
    <Alert role={role ?? "note"} variant={tone ?? "info"} className="notice">
      {icon}
      <AlertDescription>{children}</AlertDescription>
      {action && <AlertAction>{action}</AlertAction>}
    </Alert>
  );
}
/** Tooltip for icon buttons; the trigger keeps its own accessible name. */
export function Tip({
  label,
  side,
  container,
  children,
}: {
  label: ReactNode;
  side?: ComponentProps<typeof TooltipContent>["side"];
  container?: HTMLElement | null;
  children: ReactElement;
}) {
  return (
    <Tooltip>
      <TooltipTrigger render={children} />
      <TooltipContent side={side} container={container ?? undefined}>
        {label}
      </TooltipContent>
    </Tooltip>
  );
}
/** Destructive confirmation; stays open while the action runs. */
export function Confirm({
  title,
  description,
  action,
  busy,
  error,
  confirm,
  close,
}: {
  title: string;
  description?: ReactNode;
  action: string;
  busy: boolean;
  error: string;
  confirm: () => void;
  close: () => void;
}) {
  return (
    <AlertDialog
      open
      onOpenChange={(open) => {
        if (!open && !busy) close();
      }}
    >
      <AlertDialogContent className="gl-dialog is-sm is-alert">
        <AlertDialogHeader className="gl-dialog-header">
          <AlertDialogTitle>{title}</AlertDialogTitle>
        </AlertDialogHeader>
        <div className="gl-dialog-body">
          {description && (
            <AlertDialogDescription>{description}</AlertDialogDescription>
          )}
          <ErrorBox message={error} />
        </div>
        <AlertDialogFooter className="gl-dialog-footer">
          <AlertDialogCancel disabled={busy}>取消</AlertDialogCancel>
          <AlertDialogAction
            variant="destructive"
            disabled={busy}
            onClick={confirm}
          >
            {busy && <Spinner />}
            {action}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
export type ModalSize = "sm" | "md" | "lg" | "xl";
/**
 * One dialog frame for the whole console: sticky header and footer, a scrolling
 * body, fixed widths per size, and a bottom sheet on phones.
 */
export function Modal({
  title,
  meta,
  description,
  children,
  footer,
  close,
  busy = false,
  size = "md",
  className,
  bodyClassName,
  finalFocus,
  onKeyDown,
}: {
  title: ReactNode;
  /** Small data shown beside the title (IDs, revisions, status). */
  meta?: ReactNode;
  /** Data line under the title. Not for instructions. */
  description?: ReactNode;
  children: ReactNode;
  footer?: ReactNode;
  close: () => void;
  busy?: boolean;
  size?: ModalSize;
  className?: string;
  bodyClassName?: string;
  finalFocus?: () => HTMLElement | null;
  onKeyDown?: ComponentProps<typeof DialogContent>["onKeyDown"];
}) {
  const frame = useRef<HTMLDivElement>(null);
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !busy) close();
      }}
    >
      <DialogContent
        ref={frame}
        initialFocus={() =>
          frame.current?.contains(document.activeElement)
            ? false
            : frame.current
        }
        finalFocus={finalFocus}
        onKeyDown={onKeyDown}
        variant="flush"
        showCloseButton={!busy}
        closeLabel="关闭对话框"
        className={cn(
          "gl-dialog",
          {
            "is-sm": size === "sm",
            "is-md": size === "md",
            "is-lg": size === "lg",
            "is-xl": size === "xl",
          },
          className,
        )}
      >
        <DialogHeader className="gl-dialog-header">
          <DialogTitle>{title}</DialogTitle>
          {meta && <div className="gl-dialog-meta">{meta}</div>}
          {description && (
            <DialogDescription className="gl-dialog-subtitle">
              {description}
            </DialogDescription>
          )}
        </DialogHeader>
        <DialogBody className={cn("gl-dialog-body", bodyClassName)}>
          {children}
        </DialogBody>
        {footer && (
          <DialogFooter className="gl-dialog-footer">{footer}</DialogFooter>
        )}
      </DialogContent>
    </Dialog>
  );
}
/** Footer group pinned to the left edge (status, progress). */
export function FooterStart({ children }: { children: ReactNode }) {
  return <div className="gl-dialog-footer-start">{children}</div>;
}
export function copyText(value: string, label = "已复制") {
  if (!navigator.clipboard) {
    toast.add({ type: "error", title: "复制失败" });
    return;
  }
  navigator.clipboard
    .writeText(value)
    .then(() => toast.add({ type: "success", title: label }))
    .catch(() => toast.add({ type: "error", title: "复制失败" }));
}
/** Icon button that copies an identifier or revision. */
export function CopyButton({
  value,
  label = "复制",
  className,
}: {
  value: string;
  label?: string;
  className?: string;
}) {
  return (
    <CopyControl
      content={value}
      className={className}
      aria-label={`${label} ${value}`}
      label={label}
      copiedLabel="已复制"
      onCopyError={() => toast.add({ type: "error", title: "复制失败" })}
    />
  );
}
/** Monospace identifier with a full-value tooltip and copy button. */
export function IdText({
  value,
  short,
  copy = true,
  className,
}: {
  value: string;
  short?: string;
  copy?: boolean;
  className?: string;
}) {
  return (
    <span className={cn("id-text", className)}>
      <span className="mono" title={value}>
        {short ?? value}
      </span>
      {copy && <CopyButton value={value} label="复制标识" />}
    </span>
  );
}
/** Relative time with the exact local time in a tooltip. */
export function RelativeTime({
  value,
  plain = false,
}: {
  value: string;
  /** Inside another control: native title instead of a focusable tooltip. */
  plain?: boolean;
}) {
  const [now, setNow] = useState<number>();
  useEffect(() => {
    setNow(Date.now());
    const timer = setInterval(() => setNow(Date.now()), 60_000);
    return () => clearInterval(timer);
  }, []);
  const text = now === undefined ? fullTime(value) : relativeTime(value, now);
  if (plain)
    return (
      <time dateTime={value} className="relative-time" title={fullTime(value)}>
        {text}
      </time>
    );
  return (
    <Tip label={fullTime(value)}>
      <time dateTime={value} className="relative-time" tabIndex={0}>
        {text}
      </time>
    </Tip>
  );
}
/** "+3 ~2 −1" chips; zero parts stay visible but muted. */
export function DiffStat({
  added,
  modified,
  deleted,
  className,
}: {
  added?: string | number | bigint;
  modified?: string | number | bigint;
  deleted?: string | number | bigint;
  className?: string;
}) {
  const part = (kind: string, sign: string, label: string, value: unknown) => (
    <span
      className={cn("diff-stat-part", `is-${kind}`, {
        "is-zero": String(value ?? "0") === "0",
      })}
      title={`${label} ${count(value as string)}`}
    >
      <span aria-hidden="true">{sign}</span>
      <span className="sr-only">{label} </span>
      {count(value as string)}
    </span>
  );
  return (
    <span className={cn("diff-stat", className)}>
      {part("added", "+", "新增", added)}
      {part("modified", "~", "修改", modified)}
      {part("deleted", "−", "删除", deleted)}
    </span>
  );
}
/** Skeleton rows sized like list items, for dialogs and panels. */
export function ListSkeleton({ rows = 4 }: { rows?: number }) {
  return (
    <div className="list-skeleton" role="status" aria-label="正在加载">
      {Array.from({ length: rows }, (_, i) => (
        <div key={i}>
          <Skeleton className="h-4 w-14" />
          <Skeleton className="h-4 flex-1" />
          <Skeleton className="h-4 w-20" />
        </div>
      ))}
    </div>
  );
}
/** Tracks a CSS media query; false during server rendering. */
export function useMedia(query: string) {
  const [matches, setMatches] = useState(false);
  useEffect(() => {
    const list = window.matchMedia(query);
    const update = () => setMatches(list.matches);
    update();
    list.addEventListener("change", update);
    return () => list.removeEventListener("change", update);
  }, [query]);
  return matches;
}
export function usePage<T>(
  load: (after: string) => Promise<{
    rows: T[];
    next?: string;
    identity?: string;
    accept?: () => void;
  }>,
  refresh: string | number,
) {
  const [cursors, setCursors] = useState([""]);
  const [rows, setRows] = useState<T[]>([]);
  const [next, setNext] = useState<string>();
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState("");
  const [retry, setRetry] = useState(0);
  const identity = useRef<string | undefined>(undefined);
  const after = cursors.at(-1)!;
  useEffect(() => {
    let active = true;
    setBusy(true);
    setError("");
    setRows([]);
    setNext(undefined);
    load(after)
      .then((data) => {
        if (active) {
          if (
            after &&
            identity.current !== undefined &&
            data.identity !== identity.current
          )
            throw new Error("审阅内容已变化，请刷新列表，从第一页重新查看。");
          identity.current = data.identity;
          data.accept?.();
          setRows(data.rows);
          setNext(data.next);
        }
      })
      .catch((e) => {
        if (active) setError(e.message);
      })
      .finally(() => {
        if (active) setBusy(false);
      });
    return () => {
      active = false;
    };
    // The owning page remounts when project, dataset, workspace or operation changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [after, refresh, retry]);
  const reset = () => {
    setCursors([""]);
    setRetry((n) => n + 1);
  };
  const footer = (
    <div className="pagination">
      <span>
        第 {cursors.length} 页 · 本页 {rows.length} 项
      </span>
      <div className="pagination-actions">
        <IconButton
          label="刷新列表"
          size="sm"
          tooltip
          onClick={reset}
          disabled={busy}
        >
          {busy ? <Spinner /> : <RefreshCw />}
        </IconButton>
        <ButtonGroup aria-label="分页">
          <Button
            variant="outline"
            size="sm"
            disabled={busy || cursors.length === 1}
            onClick={() => setCursors((c) => c.slice(0, -1))}
          >
            <ArrowLeft />
            上一页
          </Button>
          <Button
            variant="outline"
            size="sm"
            disabled={busy || !next}
            onClick={() => setCursors((c) => [...c, next!])}
          >
            下一页
            <ArrowRight />
          </Button>
        </ButtonGroup>
      </div>
    </div>
  );
  return {
    rows,
    busy,
    error,
    footer,
    reset,
    hasPrevious: cursors.length > 1,
  };
}
export function listPage<T extends { id: string }>(rows: T[]) {
  return { rows, next: rows.length === 20 ? rows.at(-1)!.id : undefined };
}
