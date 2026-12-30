import { afterEach, expect, it, rs } from "@rstest/core";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

import { LinkedInToolPanel } from "@/components/workspace/tools/linkedin-tool-panel";

const mocks = rs.hoisted(() => ({ publish: rs.fn() }));

rs.mock("@/core/tools/hooks", () => {
  const query = () => ({ data: undefined, isLoading: false, error: null });
  const mutation = () => ({ isPending: false, mutateAsync: rs.fn() });
  return {
    useLinkedInCampaigns: query,
    useLinkedInIntents: query,
    useLinkedInProspects: query,
    useLinkedInStatus: query,
    useCreateLinkedInCampaign: mutation,
    useDeleteLinkedInCampaign: mutation,
    useDisconnectLinkedIn: mutation,
    useImportLinkedInProspects: mutation,
    usePublishLinkedInPost: () => ({
      isPending: false,
      mutateAsync: mocks.publish,
    }),
    usePullGhlContactsToLinkedIn: mutation,
    usePushLinkedInProspectToGhl: mutation,
    useRecordLinkedInIntentOutcome: mutation,
    useRenderLinkedInPreview: mutation,
    useStageLinkedInCampaign: mutation,
    useStartLinkedInOAuth: mutation,
    useUpdateLinkedInCampaign: mutation,
    useUpdateLinkedInConfig: mutation,
    useVerifyLinkedInConnection: mutation,
  };
});

afterEach(cleanup);

it.each([
  [{ published: true, post_id: "urn:li:share:1" }, /^Published live .*share:1/],
  [{ published: false, post_id: "" }, /^Status unknown\. .*Check LinkedIn/],
  [{ published: true, post_id: "" }, /^Status unknown\. .*Check LinkedIn/],
])("says what LinkedIn confirmed for %j", async (result, message) => {
  mocks.publish.mockResolvedValue({ dry_run: false, ...result });
  render(<LinkedInToolPanel />);
  fireEvent.change(screen.getByLabelText("Post Commentary"), {
    target: { value: "Hello" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Publish Post" }));
  expect(await screen.findByText(message)).toBeTruthy();
});
