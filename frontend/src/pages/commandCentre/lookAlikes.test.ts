import { expect, test } from "vitest";
import { lookAlikes } from "./PocketHistory";

test("the same place spelt two ways in Pocket HRMS is flagged, different places are not", () => {
  expect(lookAlikes(["ROORKEE", "SAHAANPUR", "SAHARANPUR", "MUZAFFARNAGAR", "DELHI", "DELHI-HO", "KARNATAKA", "Not set"]))
    .toEqual([["SAHAANPUR", "SAHARANPUR"]]);
  expect(lookAlikes(["Noida", "Rudrapur", "Roorkee", "HO Delhi", "Haridwar"])).toEqual([]);
});
