import type { Metadata } from "next";
import { Suspense } from "react";

import { ToolsHub } from "@/components/workspace/tools/tools-hub";

export const metadata: Metadata = {
  title: "Tools | MomoBot",
  description:
    "LinkedIn Dev and Outreach, GoHighLevel API v2, RFP Builder, and Upwork MRR Engine inside MomoBot.",
};

export default function WorkspaceToolsPage() {
  return (
    <Suspense
      fallback={
        <div
          role="status"
          className="text-muted-foreground flex h-full w-full items-center justify-center p-8 text-sm"
        >
          Loading MomoBot Tools...
        </div>
      }
    >
      <ToolsHub />
    </Suspense>
  );
}
