# GitHub draft pull requests

`prepare_pull_request` validates an immutable plan without network access. Construct
`GitHubClient` with a caller-provided token and an explicitly authorized repository,
head branch, and base branch, then call `create_draft(plan)`. Both branches must
be non-`main`; only same-repository heads on GitHub.com are supported. The caller
must obtain authorization and ensure the branches and contents are appropriate;
this client does not push, validate code, check branch protection, or merge.

The client lists open PRs filtered by head/base and returns a verified existing
draft, or sends a `draft: true` creation request. Existing non-draft PRs,
ambiguous/incomplete results, and malformed responses fail closed. An uncertain
POST is not automatically retried: call again to reconcile first. Concurrent
creators can race between lookup and POST; GitHub may reject one, and the caller
must reconcile again. No exactly-once guarantee is possible here. Pagination is
not followed; a full first page or any Link header causes failure. No PR is
updated to match a changed title/body. GitHub permissions, plan support, branch
existence, and policies can prevent creation. No checks here certify a change as
safe or approved. The token stays in memory; requests use only api.github.com,
with redirects and environment proxies disabled. Never log credentials.

GitHub's official REST documentation for [list and create pull requests](https://docs.github.com/en/rest/pulls/pulls?apiVersion=2022-11-28) specifies the head `owner:branch` and base filters, the create `draft` flag, and the required Pull requests permissions (read for listing, write for creation). Use a minimally scoped token for the authorized repository.
