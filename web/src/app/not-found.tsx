import { buttonVariants } from "@/components/ui/button";
import {
  Empty,
  EmptyMedia,
  EmptyHeader,
  EmptyTitle,
  EmptyDescription,
  EmptyContent,
} from "@/components/ui/empty";
import { Compass } from "lucide-react";
import Link from "next/link";
export default function NotFound() {
  return (
    <main className="fatal">
      <Empty variant="transparent">
        <EmptyHeader>
          <EmptyMedia variant="icon">
            <Compass />
          </EmptyMedia>
          <EmptyTitle>
            <h1>页面不存在</h1>
          </EmptyTitle>
          <EmptyDescription>请检查地址，或返回项目列表。</EmptyDescription>
        </EmptyHeader>
        <EmptyContent>
          <div className="flex gap-2">
            <Link href="/projects" className={buttonVariants()}>
              返回项目列表
            </Link>
          </div>
        </EmptyContent>
      </Empty>
    </main>
  );
}
