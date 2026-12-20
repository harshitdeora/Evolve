# Decisions

- Python-first bounded targets; do not claim arbitrary Python equivalence or production infrastructure replication.
- Node 22.18+ and the official published `@future-agi/omega-*` packages are the event's recommended starting point. Verify installed exports before use.
- Tirion is the primary development agent; runtime headless mode requires separately configured provider credentials. No assumption that ChatGPT Plus supplies API credits.
- SonarQube Cloud organization `harshitdeora`, project `harshitdeora_Evolve`, server `https://sonarcloud.io`; direct CI/API integration, no Vortex and no weakened gate.
- Default to fail closed on missing isolation, quality evidence or authorization. A short test is not six-hour evidence.
- At initial inspection Python 3.14.0, Node 22.19.0 and Docker CLI 29.2.1 were present; Docker daemon was unavailable and PowerShell blocked `npm` script execution. Docker Desktop later became reachable after a startup timeout; its named pipe required access outside the shell filesystem sandbox. Use `npm.cmd` on Windows.
- The official event rules require code, agents and SonarQube project created during the hackathon. The user states the SonarQube project already exists; its creation timestamp and eligibility have not been verified. Do not claim eligibility without confirming.
