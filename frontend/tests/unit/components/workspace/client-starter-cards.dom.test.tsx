import { describe, expect, it, rstest } from "@rstest/core";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

import {
  CLIENT_STARTER_CARDS,
  ClientStarterCards,
} from "@/components/workspace/chats/client-starter-cards";

rstest.mock("@/core/autonomy/api", () => ({
  escalateToManager: rstest.fn(async () => ({
    ok: true,
    escalation_id: "esc-1",
    status: "pending",
    title: "Manager Escalation: Account manager help requested from workspace",
  })),
}));

describe("ClientStarterCards", () => {
  it("renders all 5 local-business starter cards and submits the chosen prompt", () => {
    const onSelect = rstest.fn();
    render(<ClientStarterCards onSelectPrompt={onSelect} showEscalate={false} />);
    expect(CLIENT_STARTER_CARDS).toHaveLength(5);

    const card = screen.getByTestId("starter-card-connect-all");
    fireEvent.click(card);
    expect(onSelect).toHaveBeenCalledTimes(1);
    expect(onSelect.mock.calls[0]?.[0]).toContain("Connect all my enabled business profiles");
    expect(screen.queryByTestId("escalate-to-manager-btn")).toBeNull();
  });

  it("escalates to a Momentum Account Manager when clicked", async () => {
    render(<ClientStarterCards onSelectPrompt={rstest.fn()} showEscalate />);
    const btn = screen.getByTestId("escalate-to-manager-btn");
    fireEvent.click(btn);
    await waitFor(() => {
      expect(screen.getByText(/Sent to your Momentum Manager/i)).toBeTruthy();
    });
  });
});
