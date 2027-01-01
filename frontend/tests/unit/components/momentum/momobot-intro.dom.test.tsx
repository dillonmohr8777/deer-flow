import { afterEach, beforeEach, describe, expect, it, rs } from "@rstest/core";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

import LoginPage from "@/app/(auth)/login/page";
import { useIntroMotion } from "@/components/momentum/momobot/intro-motion";
import { ScrapbookBackdrop } from "@/components/momentum/momobot/scrapbook-backdrop";
import { enUS } from "@/core/i18n/locales/en-US";

rs.mock("next/navigation", () => ({
  useRouter: () => ({ push: () => undefined }),
  useSearchParams: () => new URLSearchParams(),
}));
rs.mock("next-themes", () => ({
  useTheme: () => ({ theme: "light", resolvedTheme: "light" }),
}));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ isAuthenticated: false }),
}));
rs.mock("@/core/i18n/hooks", () => ({ useI18n: () => ({ t: enUS }) }));

function mockMedia({ reduce }: { reduce: boolean }) {
  window.matchMedia = ((query: string) => ({
    matches: query.includes("reduced-motion") ? reduce : false,
    media: query,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  })) as unknown as typeof window.matchMedia;
}

function Intro() {
  const motion = useIntroMotion();
  return (
    <div data-treatment="paper">
      <ScrapbookBackdrop motion={motion} tone="royal" />
    </div>
  );
}

let play: ReturnType<typeof rs.spyOn>;

beforeEach(() => {
  play = rs
    .spyOn(HTMLMediaElement.prototype, "play")
    .mockResolvedValue(undefined);
  rs.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(
    () => undefined,
  );
});

afterEach(() => {
  cleanup();
  rs.restoreAllMocks();
});

describe("MomoBot intro", () => {
  it("renders a still collage background with no looping video or doves", () => {
    mockMedia({ reduce: false });
    const { container } = render(<Intro />);
    const img = container.querySelector("img");
    expect(img?.getAttribute("src")).toBe("/momentum/films/momo-collage.webp");
    expect(container.querySelector("video")).toBeNull();
    expect(container.querySelector("[data-tone] svg")).toBeNull();
    expect(play).not.toHaveBeenCalled();
  });

  it("pause control toggles motion state for foreground motion", () => {
    mockMedia({ reduce: false });
    const { container } = render(<Intro />);
    expect(
      container.querySelector("[data-live]")?.getAttribute("data-live"),
    ).toBe("true");

    fireEvent.click(screen.getByRole("button", { name: "Pause motion" }));
    expect(
      container.querySelector("[data-live]")?.getAttribute("data-live"),
    ).toBe("false");

    fireEvent.click(screen.getByRole("button", { name: "Play motion" }));
    expect(
      container.querySelector("[data-live]")?.getAttribute("data-live"),
    ).toBe("true");
  });

  it("reduced motion shows the still collage and hides the motion toggle", () => {
    mockMedia({ reduce: true });
    const { container } = render(<Intro />);
    expect(container.querySelector("img")?.getAttribute("src")).toBe(
      "/momentum/films/momo-collage.webp",
    );
    expect(container.querySelector("video")).toBeNull();
    expect(play).not.toHaveBeenCalled();
    expect(screen.queryByRole("button", { name: /motion/ })).toBeNull();
    expect(container.querySelector("svg")).toBeNull();
  });
});

describe("sign in", () => {
  it("names the product in the heading: Sign in to MomoBot", () => {
    mockMedia({ reduce: true });
    rs.spyOn(globalThis, "fetch").mockImplementation(
      async () =>
        new Response(JSON.stringify({ needs_setup: false, providers: [] })),
    );
    render(<LoginPage />);
    expect(
      screen.getByRole("heading", { level: 1, name: "Sign in to MomoBot" }),
    ).toBeDefined();
    expect(screen.getByText("MomoBot")).toBeDefined();
    expect(screen.getByAltText("Momentum")).toBeDefined();
  });
});
