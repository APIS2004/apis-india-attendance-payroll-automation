"""Central workforce data service (Module 3 data platform; decision D1 in docs/architecture/PLATFORM_ASSESSMENT_AND_PLAN.md).

The ONE place modules read employee information from:
  * identity and organisation come from Pocket HRMS (`pocket_employee`, authoritative);
  * routing data that Pocket HRMS does not have (team-lead / HOD / manager emails, Sub split ID, routing issues,
    also-to, holiday state) comes from the local routing overlays, keyed by employee code - the Module 1 routing
    master (`employee`) and the Module 2 field-sales staff list (`sales_employee`);
  * every value carries its source; disagreements are reported by `conflicts()` for HR, never resolved silently.
Read-only: nothing here writes to any table.
"""

from workforce.service import (  # noqa: F401
    Conflict,
    Person,
    Routing,
    classification,
    conflicts,
    norm_code,
    people,
    person,
    punches,
    routing,
)
