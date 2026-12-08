import { describe, expect, it } from "vitest";
import type { Employee } from "../api/types";
import { routingGap } from "./EmployeesPage";
import { changeSummary } from "./FromPocketCard";

describe("employees from Pocket HRMS", () => {
  it("summarises what mapping would change", () => {
    expect(changeSummary({ counts: { add: 0, update: 0, left: 0, restore: 0 }, fields: {} })).toBe("Nothing to change");
    expect(changeSummary({ counts: { add: 2, update: 3, left: 1, restore: 0 }, fields: { Department: 2, HOD: 1 } }))
      .toBe("2 to add · 3 field updates (Department 2, HOD 1) · 1 to mark Left");
  });

  it("flags active people nobody is emailed about", () => {
    const e = { status: "ACTIVE", hod_email: "", team_lead_email: "" } as Employee;
    expect(routingGap(e)).toBe(true);
    expect(routingGap({ ...e, hod_email: "hod@apis.example" })).toBe(false);
    expect(routingGap({ ...e, team_lead_email: "lead@apis.example" })).toBe(false);
    expect(routingGap({ ...e, status: "LEFT" })).toBe(false);
  });
});
