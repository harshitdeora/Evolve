# Hackathon submission preparation

This is a factual preparation checklist, not a claim that any event criterion is satisfied. Keep every box unchecked until the item has been independently verified and the supporting evidence is retained. Do not infer compliance from unit tests, plans, examples, or this document. **Never fabricate measurements, logs, screenshots, videos, deployment status, quality-gate results, run duration, crash behavior, or any other evidence.** If an item is incomplete or unverified, say so plainly in the submission.

## Submission facts to verify

- [ ] Confirm current official event rules, eligibility, deadline, required artifacts, and judging criteria from the official source; record the source and date checked.
- [ ] Confirm repository is public, licensed as required, and contains only intended public material; verify the actual repository URL and license.
- [ ] Confirm project and SonarQube project eligibility against the rules, including project creation timing where applicable.
- [ ] Run and record the unchanged main quality gate from the required CI/system; preserve the actual run URL, commit, timestamp, and result. Do not report a passing gate without that evidence.
- [ ] Verify all ten evolutionary feature acceptance criteria individually against the authoritative blueprint and current implementation. Link concrete evidence for each; do not treat implemented foundations as completed features.
- [ ] If claiming the required six-hour unattended run, execute the actual required workload and retain authentic start/end times, logs, run identity, and independently reviewable results. Otherwise disclose that it has not been demonstrated.
- [ ] If claiming crash recovery, perform the required crash test in the real application workflow and retain authentic records. A unit test or simulated recovery is not a crash demonstration.
- [ ] If claiming deployment, deploy to the intended supported environment and verify it there; retain configuration/version and actual verification evidence. Do not imply deployment is verified based on rendered configuration or local build.
- [ ] If claiming candidate correctness or performance, use independent behavioral validation and trustworthy measurement procedures; preserve raw observations and protocol. Do not present candidate-returned timing, sample fixtures, or benchmark comparison status as proof.
- [ ] If including a demo video, record the actual software and actual outcomes, preserve the original recording, and accurately label any simulated or unavailable parts.
- [ ] Review every statement, chart and screenshot in the final submission against its source evidence; remove unsupported claims and disclose limitations.

## Three-minute demo script

Use a timer. This is a plan, not evidence that the demo works. Use the actual current application and truthful live or recorded outputs. If a step is unavailable, say so and show an honest empty state or describe the limitation; do not stage a fake success.

**0:00–0:25 — Scope and status**  
“Here is the project as it exists today. I’ll distinguish implemented foundations from unverified or incomplete requirements. Tests and interface elements are not proof of end-to-end acceptance.” Briefly state the checked-out commit and the environment actually used.

**0:25–0:55 — Architecture and safety boundary**  
Show the actual architecture and candidate execution boundary. Explain what is restricted and what remains trusted. State that the documented Docker checks do not establish a complete hostile-code security boundary, and candidate-controlled outputs are not independently trustworthy.

**0:55–1:35 — Existing workflow**  
Show only a workflow that can genuinely be run in this environment. Identify which steps are real and which are mocked, supplied, or not integrated. If showing the parent-clock container comparison, explain that it times complete fresh `DockerRunner.run` calls including startup and teardown, and is not isolated function timing, correctness proof, or evidence of a validated optimization win.

**1:35–2:10 — Evidence and limitations**  
Open the actual test or run record and identify its commit, environment, and scope. Do not relabel unit tests, fixtures, mock responses, finite sampled matches, or caller-supplied observations as production validation or experimental evidence. State plainly if no real result is available.

**2:10–2:40 — Deployment and quality gate**  
Show the deployment and quality-gate status only if actually verified in the target environment. Rendered configuration, local builds, mocked API tests, and a configured CI workflow do not establish production deployment or a passing remote gate. Otherwise say verification is pending.

**2:40–3:00 — Close with honest next steps**  
Summarize what remains unverified, including any missing acceptance criteria, six-hour run, crash test, deployment, or submission artifacts. Do not claim requirements met unless the retained evidence supports each claim.

## Present status from project records

`PROGRESS.md` records a partially implemented foundation and explicitly lists major acceptance criteria, six-hour run, crash demo, production deployment, and submission as pending/not yet evidenced. Re-read it immediately before submission; this summary is not a substitute for current verification. The benchmark documentation describes measurement limitations and does not provide experimental claims.
