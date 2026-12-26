import { render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";

describe("App", () => {
  beforeEach(() => {
    sessionStorage.clear();
  });

  it("shows the Keycloak realm login screen without a session", async () => {
    vi.stubGlobal("fetch", vi.fn());
    render(<App />);

    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "ZTNaaS Manager" })).toBeInTheDocument();
    });
    expect(screen.getByLabelText("Keycloak realm")).toHaveValue("master");
    expect(screen.getByRole("button", { name: "Keycloak でログイン" })).toBeInTheDocument();
  });
});
