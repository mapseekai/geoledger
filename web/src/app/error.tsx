"use client";
import { Button, buttonVariants } from "@/components/ui/button";
import {
  Empty,
  EmptyMedia,
  EmptyHeader,
  EmptyTitle,
  EmptyDescription,
  EmptyContent,
} from "@/components/ui/empty";
import { ServerCrash } from "lucide-react";
export default function ErrorPage({ reset }: { reset: () => void }) {
  return (
    <main className="fatal">
      <Empty variant="transparent">
        <EmptyHeader>
          <EmptyMedia variant="icon">
            <ServerCrash />
          </EmptyMedia>
          <EmptyTitle>
            <h1>控制台暂时不可用</h1>
          </EmptyTitle>
          <EmptyDescription>
            请检查 Web 服务配置与后端连接后重试。
          </EmptyDescription>
        </EmptyHeader>
        <EmptyContent>
          <div className="flex gap-2">
            <Button onClick={reset}>重试</Button>
            <a href="/login" className={buttonVariants({ variant: "outline" })}>
              返回登录
            </a>
          </div>
        </EmptyContent>
      </Empty>
    </main>
  );
}
