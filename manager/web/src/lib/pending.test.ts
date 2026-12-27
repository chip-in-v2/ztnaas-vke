import { afterEach, describe, expect, it } from "vitest";
import { beginPending, isPending, subscribePending, trackPending } from "./pending";

const completions: Array<() => void> = [];

afterEach(() => {
  while (completions.length) completions.pop()?.();
});

describe("pending requests", () => {
  it("tracks overlapping work until every request completes", () => {
    const states: boolean[] = [];
    const unsubscribe = subscribePending((pending) => states.push(pending));
    const completeFirst = beginPending();
    const completeSecond = beginPending();
    completions.push(completeFirst, completeSecond);

    completeFirst();
    expect(isPending()).toBe(true);
    completeSecond();
    expect(isPending()).toBe(false);
    expect(states).toEqual([false, true, false]);
    unsubscribe();
  });

  it("clears pending state when tracked work fails", async () => {
    await expect(
      trackPending(Promise.reject(new Error("request failed"))),
    ).rejects.toThrow("request failed");

    expect(isPending()).toBe(false);
  });
});
