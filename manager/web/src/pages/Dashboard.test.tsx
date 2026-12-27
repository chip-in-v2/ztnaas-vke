import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { ProfileAvatar } from "./Dashboard";
import type { Profile } from "../types";

const profile: Profile = {
  subject: "owner-1",
  name: "Taro Yamada",
  email: "taro@example.com",
  gravatar_url: "https://www.gravatar.com/avatar/example?s=64&d=404",
  roles: ["TenantOwner"],
  realm: "master",
};

describe("ProfileAvatar", () => {
  it("shows Gravatar when configured", () => {
    render(<ProfileAvatar profile={profile} />);

    expect(screen.getByRole("img", { name: "Taro YamadaのGravatar" }))
      .toHaveAttribute("src", profile.gravatar_url);
  });

  it("falls back to initials when Gravatar cannot be loaded", () => {
    render(<ProfileAvatar profile={profile} />);

    fireEvent.error(screen.getByRole("img", { name: "Taro YamadaのGravatar" }));

    expect(screen.queryByRole("img")).not.toBeInTheDocument();
    expect(screen.getByText("TY")).toHaveAttribute("aria-hidden", "false");
  });
});
