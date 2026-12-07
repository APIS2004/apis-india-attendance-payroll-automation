# Command Centre UI/UX audit

| Item | Result |
|---|---|
| Hero | Three labelled 3D columns (HO, Plant, Sales) turning slowly; height and colour = attendance; source and date in the key, tooltip and accessible label; click HO/Plant for the people, Sales scrolls to Field Sales |
| Reduced motion / no WebGL | Flat labelled hex buttons, keyboard focusable, same text |
| Accessibility | Every column has a text equivalent (`role=img` label lists all three; flat buttons have full titles); colour always has a number beside it |
| Responsive | Checked at 375 px (no horizontal overflow) and desktop in the preview; earlier PRs covered 768/1024/1440 |
| States | Loading, error and "nothing for today yet" kept; Sales column shows grey "no day processed" instead of disappearing |
| Icons | No emoji used as icons |

Design references: `design-system/MASTER.md`, `design-system/pages/command-centre.md`. The UI UX Pro Max skill is not
installed: installing it downloads a third-party package and waits for approval.
