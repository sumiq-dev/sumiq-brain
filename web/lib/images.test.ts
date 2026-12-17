import { describe, expect, it } from "vitest";
import { fit } from "./images";

describe("fit", () => {
  it("scales the longer side down to the limit and keeps the shape", () => {
    expect(fit(4000, 2000, 480)).toEqual({ width: 480, height: 240 });
    expect(fit(1000, 3000, 480)).toEqual({ width: 160, height: 480 });
  });
  it("never enlarges an image", () => {
    expect(fit(120, 80, 480)).toEqual({ width: 120, height: 80 });
  });
  it("leaves at least one pixel of a very thin image", () => {
    expect(fit(10_000, 4, 480)).toEqual({ width: 480, height: 1 });
    expect(fit(0, 0, 480)).toEqual({ width: 1, height: 1 });
  });
});
