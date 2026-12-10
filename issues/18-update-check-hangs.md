
## Update: the server reported "Update check could not start: cockpit is not defined"

That message can only appear when `main()` reaches `checkUpdate()` with no Cockpit runtime —
which means `connect()` threw at startup (it runs first) but `attachEvents()` had already run,
so the page was half-dead and the user's click on "Check for updates" hit the live handler.
Root cause on the server: `base1/cockpit.js` did not load (404/proxy/stale cache mixing old
index.html with new app.js are the candidates).

Page-side fix: `main()` now detects a missing `cockpit` global and says so in the banner
(how to open the page correctly) instead of dying silent; test covers it (21 PASS).
