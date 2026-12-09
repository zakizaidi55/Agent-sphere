"""GitHub via the official REST API (api.github.com)."""

from __future__ import annotations

from typing import Any

from app.tools.base import RISK_READ, RISK_WRITE, RetryPolicy, ToolContext, ToolError, ToolSpec
from app.tools.providers._common import check_slug, clamp_int, pick, raise_for_status, require_credential
from app.tools.registry import register_tool

API = "https://api.github.com"
HOSTS = ["api.github.com"]


async def _get(ctx: ToolContext, path: str, params: dict[str, Any] | None = None, *, method="GET", body=None):
    creds = require_credential(ctx, "token")
    resp = await ctx.http.request(
        method, API + path, params=params, json_body=body, timeout=ctx.timeout_seconds,
        allowed_hosts=HOSTS,
        headers={"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
                 "User-Agent": "AgentSphere"},
        auth_headers={"Authorization": f"Bearer {creds['token']}"},
        credential_hosts=HOSTS,
    )
    raise_for_status(resp, provider="GitHub")
    return resp.json()


def _repo_allowed(ctx: ToolContext, owner: str, repo: str) -> None:
    allowed = [r.lower() for r in ctx.settings.get("allowedRepos") or []]
    if allowed and f"{owner}/{repo}".lower() not in allowed:
        raise ToolError("repo_not_allowed", f"Repository '{owner}/{repo}' is not allowed for this agent")


def _repo(r: dict) -> dict:
    out = pick(r, "id", "full_name", "description", "private", "html_url", "language",
               "default_branch", "open_issues_count", "stargazers_count", "updated_at", "archived")
    return out


def _issue(i: dict) -> dict:
    out = pick(i, "number", "title", "state", "html_url", "created_at", "updated_at", "comments")
    out["author"] = (i.get("user") or {}).get("login")
    out["labels"] = [l.get("name") for l in i.get("labels") or []]
    out["body"] = (i.get("body") or "")[:2000]
    return out


def _pr(p: dict, detail: bool = False) -> dict:
    out = pick(p, "number", "title", "state", "html_url", "draft", "created_at", "updated_at", "merged")
    out["author"] = (p.get("user") or {}).get("login")
    out["head"] = (p.get("head") or {}).get("ref")
    out["base"] = (p.get("base") or {}).get("ref")
    out["body"] = (p.get("body") or "")[: 4000 if detail else 500]
    if detail:
        out.update(pick(p, "mergeable", "additions", "deletions", "changed_files", "commits", "merged_at"))
    return out


async def list_repos(args, ctx):
    data = await _get(ctx, "/user/repos", {
        "per_page": clamp_int(args.get("perPage"), 30, 1, 100),
        "page": clamp_int(args.get("page"), 1, 1, 50),
        "sort": "updated",
    })
    allowed = [r.lower() for r in ctx.settings.get("allowedRepos") or []]
    repos = [_repo(r) for r in data if not allowed or r.get("full_name", "").lower() in allowed]
    return {"repositories": repos}


async def get_repo(args, ctx):
    o, r = check_slug(args["owner"], "owner"), check_slug(args["repo"], "repo")
    _repo_allowed(ctx, o, r)
    return _repo(await _get(ctx, f"/repos/{o}/{r}"))


async def list_issues(args, ctx):
    o, r = check_slug(args["owner"], "owner"), check_slug(args["repo"], "repo")
    _repo_allowed(ctx, o, r)
    data = await _get(ctx, f"/repos/{o}/{r}/issues", {
        "state": args.get("state", "open"), "per_page": clamp_int(args.get("perPage"), 30, 1, 100)})
    return {"issues": [_issue(i) for i in data if "pull_request" not in i]}


async def create_issue(args, ctx):
    o, r = check_slug(args["owner"], "owner"), check_slug(args["repo"], "repo")
    _repo_allowed(ctx, o, r)
    body = {"title": args["title"], "body": args.get("body", "")}
    if args.get("labels"):
        body["labels"] = args["labels"]
    return _issue(await _get(ctx, f"/repos/{o}/{r}/issues", method="POST", body=body))


async def list_prs(args, ctx):
    o, r = check_slug(args["owner"], "owner"), check_slug(args["repo"], "repo")
    _repo_allowed(ctx, o, r)
    data = await _get(ctx, f"/repos/{o}/{r}/pulls", {
        "state": args.get("state", "open"), "per_page": clamp_int(args.get("perPage"), 30, 1, 100)})
    return {"pullRequests": [_pr(p) for p in data]}


async def get_pr(args, ctx):
    o, r = check_slug(args["owner"], "owner"), check_slug(args["repo"], "repo")
    _repo_allowed(ctx, o, r)
    n = clamp_int(args.get("number"), 0, 1, 10**9)
    return _pr(await _get(ctx, f"/repos/{o}/{r}/pulls/{n}"), detail=True)


SETTINGS = {"type": "object", "properties": {"allowedRepos": {"type": "array", "items": {"type": "string"}}}}
_OR = {"owner": {"type": "string", "maxLength": 100}, "repo": {"type": "string", "maxLength": 100}}
_STATE = {"type": "string", "enum": ["open", "closed", "all"]}


def _spec(key, name, desc, props, required, handler, *, risk=RISK_READ):
    register_tool(ToolSpec(
        key=key, name=name, description=desc, category="github", version="1.0.0", provider="github",
        input_schema={"type": "object", "additionalProperties": False, "required": required, "properties": props},
        risk=risk, settings_schema=SETTINGS, handler=handler, timeout_seconds=20,
        retry=RetryPolicy(max_attempts=2 if risk == RISK_READ else 1),
        docs="Uses the official GitHub REST API with the connected account's token. "
        "Write tools are only usable when the agent is granted read/write access.",
    ))


_spec("github.list_repos", "List repositories", "List repositories accessible to the connected GitHub account.",
      {"perPage": {"type": "integer", "minimum": 1, "maximum": 100}, "page": {"type": "integer", "minimum": 1}}, [], list_repos)
_spec("github.get_repo", "Get repository", "Retrieve information about a repository.", _OR, ["owner", "repo"], get_repo)
_spec("github.list_issues", "List issues", "List issues (not pull requests) in a repository.",
      {**_OR, "state": _STATE, "perPage": {"type": "integer", "minimum": 1, "maximum": 100}}, ["owner", "repo"], list_issues)
_spec("github.create_issue", "Create issue", "Create a new issue in a repository (write access).",
      {**_OR, "title": {"type": "string", "minLength": 1, "maxLength": 256}, "body": {"type": "string", "maxLength": 20000},
       "labels": {"type": "array", "items": {"type": "string", "maxLength": 50}, "maxItems": 10}},
      ["owner", "repo", "title"], create_issue, risk=RISK_WRITE)
_spec("github.list_pull_requests", "List pull requests", "List pull requests in a repository.",
      {**_OR, "state": _STATE, "perPage": {"type": "integer", "minimum": 1, "maximum": 100}}, ["owner", "repo"], list_prs)
_spec("github.get_pull_request", "Get pull request", "Retrieve details of one pull request.",
      {**_OR, "number": {"type": "integer", "minimum": 1}}, ["owner", "repo", "number"], get_pr)
