import { afterEach, beforeEach, describe, expect, it, rs } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";

import { ApprovalsBody } from "@/components/workspace/approvals/approvals";
import type { Approval } from "@/core/approvals";

// The real screen, hooks and requests over a small server that keeps one action and refuses a stale approval.
const mocks = rs.hoisted(() => ({ fetch: rs.fn() }));
rs.mock("@/core/api/fetcher", () => ({ fetch: mocks.fetch }));

let row: Approval;
let sent: unknown[];
let checkAnswer: () => Response;
let client: QueryClient;

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status });

function save(patch: Partial<Approval>) {
  row = { ...row, ...patch };
  row.version = JSON.stringify([row.title, row.target, row.payload]);
}

const someoneElseSaves = (text: string) =>
  save({ payload: { service: "linkedin", text } });

async function server(url: string, init: RequestInit = {}) {
  await Promise.resolve();
  const body = (
    typeof init.body === "string" ? JSON.parse(init.body) : {}
  ) as Partial<Approval>;
  if (url.endsWith("/approve")) {
    if (row.status !== "pending") return json({ detail: "Decided" }, 409);
    if (body.version !== row.version)
      return json({ detail: "Nothing was approved." }, 409);
    sent.push(row.payload.text);
    save({ status: "executed", execution_result: { state: "scheduled" } });
    return json(row);
  }
  if (url.endsWith("/check-buffer")) return checkAnswer();
  if (init.method === "PATCH") {
    save(body);
    return json(row);
  }
  if (url.endsWith("/a1")) return json(row);
  const status = new URL(url, "http://test").searchParams.get("status");
  return json({
    approvals: !status || status === row.status ? [row] : [],
  });
}

const approve = () =>
  screen.getByRole<HTMLButtonElement>("button", { name: "Approve and send" });
const text = () => screen.getByLabelText<HTMLTextAreaElement>("Post text");
const notice = () => screen.queryByText(/This was changed after you opened it/);
const refresh = () =>
  act(async () => {
    await client.invalidateQueries();
    await new Promise((done) => setTimeout(done, 20)); // the query client tells the screen on a timer
  });

async function open(tab?: string) {
  render(
    <QueryClientProvider client={client}>
      <ApprovalsBody />
    </QueryClientProvider>,
  );
  if (tab) fireEvent.click(screen.getByRole("button", { name: tab }));
  fireEvent.click(await screen.findByText("Launch post"));
}

describe("approving what is on the screen", () => {
  beforeEach(() => {
    sent = [];
    client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    mocks.fetch.mockReset();
    mocks.fetch.mockImplementation(server);
    row = {
      id: "a1",
      action_type: "buffer_post",
      title: "Launch post",
      target: "ch_1",
      payload: { service: "linkedin", text: "Seen A" },
      original_payload: {},
      status: "pending",
      thread_id: null,
      run_id: null,
      agent_name: "momo",
      decided_by: null,
      decided_at: null,
      executed_at: null,
      execution_result: null,
      error: null,
      created_at: "2026-12-30T10:00:00Z",
      updated_at: "2026-12-30T10:00:00Z",
    };
    save({});
  });
  afterEach(cleanup);

  it("shows the new text and asks again when the post changed before the click", async () => {
    await open();
    someoneElseSaves("Unseen B");
    expect(text().value).toBe("Seen A");
    fireEvent.click(approve());
    await screen.findByRole("alert");
    expect(sent).toEqual([]);
    expect(text().value).toBe("Unseen B");
    // The second half of a double click lands on a button that is off.
    expect(approve().disabled).toBe(true);
    fireEvent.click(approve());
    expect(sent).toEqual([]);

    fireEvent.click(
      screen.getByRole("button", { name: "I have read the new version" }),
    );
    expect(notice()).toBeNull();
    expect(screen.queryByText("Nothing was approved.")).toBeNull();
    fireEvent.click(approve());
    await waitFor(() => expect(sent).toEqual(["Unseen B"]));
  });

  it("never swaps new text under an approve button that is on", async () => {
    await open();
    someoneElseSaves("Unseen B");
    await refresh();
    await waitFor(() => expect(text().value).toBe("Unseen B"));
    expect(notice()).toBeTruthy();
    expect(approve().disabled).toBe(true);
  });

  it("asks again when only the heading changed", async () => {
    await open();
    save({ title: "Other heading" });
    await refresh();
    await screen.findByRole("heading", { name: "Other heading" });
    expect(notice()).toBeTruthy();
    expect(approve().disabled).toBe(true);
  });

  it("does not ask again after the reviewer's own save", async () => {
    await open();
    fireEvent.change(text(), { target: { value: "My words" } });
    fireEvent.click(screen.getByRole("button", { name: "Save edits" }));
    await waitFor(() => expect(approve().disabled).toBe(false));
    expect(notice()).toBeNull();
    fireEvent.click(approve());
    await waitFor(() => expect(sent).toEqual(["My words"]));
  });

  it("keeps unsaved typing when someone else saves, with approve off", async () => {
    await open();
    fireEvent.change(text(), { target: { value: "Half a thou" } });
    someoneElseSaves("Unseen B");
    await refresh();
    expect(text().value).toBe("Half a thou");
    expect(approve().disabled).toBe(true);
    // Undoing the typing leaves nothing of ours to protect, so the new text comes in.
    fireEvent.change(text(), { target: { value: "Seen A" } });
    expect(text().value).toBe("Unseen B");
    expect(notice()).toBeTruthy();
    expect(approve().disabled).toBe(true);
  });

  it("stays open and says so when someone else already rejected it", async () => {
    await open();
    save({ status: "rejected", decided_at: "2026-12-30T11:00:00Z" });
    fireEvent.click(approve());
    await screen.findByText("Decided");
    expect(sent).toEqual([]);
    expect(screen.getAllByText("Rejected").length).toBeGreaterThan(1);
    expect(notice()).toBeNull();
  });

  it("shows the doubt a failed check left behind", async () => {
    save({
      status: "executed",
      execution_result: { state: "scheduled", post_id: "p1" },
    });
    checkAnswer = () => {
      save({ execution_result: { state: "unknown", post_id: "p1" } });
      return json({ detail: "Buffer stopped answering." }, 502);
    };
    await open("Handled");
    expect(screen.getAllByText("Queued in Buffer")).toHaveLength(2);
    fireEvent.click(screen.getByRole("button", { name: "Check Buffer" }));
    await screen.findByText("Buffer stopped answering.");
    expect(screen.queryByText("Queued in Buffer")).toBeNull();
    expect(screen.getAllByText("Status unknown")).toHaveLength(2);
  });
});
