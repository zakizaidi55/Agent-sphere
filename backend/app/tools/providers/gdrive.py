"""Google Drive v3 (read-only operations). Uses the connection's OAuth access
token; scopes granted at consent time are enforced by Google itself."""

from __future__ import annotations

import re
from typing import Any

from app.tools.base import RetryPolicy, ToolContext, ToolError, ToolSpec
from app.tools.providers._common import clamp_int, pick, raise_for_status, require_credential
from app.tools.registry import register_tool

API = "https://www.googleapis.com/drive/v3"
HOSTS = ["www.googleapis.com"]
_ID = re.compile(r"^[A-Za-z0-9_-]{5,128}$")
FIELDS = "id,name,mimeType,size,modifiedTime,webViewLink,parents,owners(displayName)"
EXPORTS = {
    "application/vnd.google-apps.document": "text/plain",
    "application/vnd.google-apps.spreadsheet": "text/csv",
    "application/vnd.google-apps.presentation": "text/plain",
}
READABLE = ("text/", "application/json")
MAX_READ_BYTES = 200_000


async def _req(ctx: ToolContext, path: str, params=None):
    creds = require_credential(ctx, "access_token")
    resp = await ctx.http.request(
        "GET", API + path, params=params, timeout=ctx.timeout_seconds, allowed_hosts=HOSTS,
        max_bytes=MAX_READ_BYTES * 2, auth_headers={"Authorization": f"Bearer {creds['access_token']}"},
        credential_hosts=HOSTS,
    )
    raise_for_status(resp, provider="Google Drive")
    return resp


def _file(f: dict) -> dict:
    out = pick(f, "id", "name", "mimeType", "size", "modifiedTime", "webViewLink")
    out["owners"] = [o.get("displayName") for o in f.get("owners") or []]
    return out


def _allowed_folders(ctx: ToolContext) -> list[str]:
    return [f for f in ctx.settings.get("allowedFolderIds") or [] if isinstance(f, str)]


def _check_file_allowed(ctx: ToolContext, meta: dict) -> None:
    folders = _allowed_folders(ctx)
    if folders and not set(meta.get("parents") or []) & set(folders):
        raise ToolError("file_not_allowed", "This file is outside the folders enabled for this agent")


async def list_files(args, ctx):
    folders = _allowed_folders(ctx)
    folder = args.get("folderId")
    clauses = ["trashed = false"]
    if folder:
        if not _ID.fullmatch(folder):
            raise ToolError("invalid_argument", "Invalid folderId")
        if folders and folder not in folders:
            raise ToolError("file_not_allowed", "This folder is not enabled for this agent")
        clauses.append(f"'{folder}' in parents")
    elif folders:
        clauses.append("(" + " or ".join(f"'{f}' in parents" for f in folders if _ID.fullmatch(f)) + ")")
    if args.get("nameContains"):
        term = args["nameContains"].replace("\\", "\\\\").replace("'", "\\'")
        clauses.append(f"name contains '{term}'")
    resp = await _req(ctx, "/files", {
        "q": " and ".join(clauses), "pageSize": clamp_int(args.get("pageSize"), 20, 1, 100),
        "fields": f"files({FIELDS})", "orderBy": "modifiedTime desc"})
    return {"files": [_file(f) for f in resp.json().get("files", [])]}


async def get_file(args, ctx):
    if not _ID.fullmatch(args["fileId"]):
        raise ToolError("invalid_argument", "Invalid fileId")
    meta = (await _req(ctx, f"/files/{args['fileId']}", {"fields": FIELDS})).json()
    _check_file_allowed(ctx, meta)
    return _file(meta)


async def read_file(args, ctx):
    if not _ID.fullmatch(args["fileId"]):
        raise ToolError("invalid_argument", "Invalid fileId")
    fid = args["fileId"]
    meta = (await _req(ctx, f"/files/{fid}", {"fields": FIELDS})).json()
    _check_file_allowed(ctx, meta)
    mime = meta.get("mimeType", "")
    if mime in EXPORTS:
        resp = await _req(ctx, f"/files/{fid}/export", {"mimeType": EXPORTS[mime]})
    elif mime.startswith(READABLE):
        resp = await _req(ctx, f"/files/{fid}", {"alt": "media"})
    else:
        raise ToolError("unsupported_type", f"Content of '{mime}' files cannot be read")
    text = resp.text()
    truncated = len(text) > MAX_READ_BYTES // 4
    return {"file": _file(meta), "content": text[: MAX_READ_BYTES // 4], "truncated": truncated}


def _validate_settings(settings):
    v = settings.get("allowedFolderIds")
    if v is not None and not (isinstance(v, list) and all(isinstance(i, str) and _ID.fullmatch(i) for i in v)):
        raise ValueError("allowedFolderIds must be a list of Drive folder IDs")


for _key, _name, _desc, _props, _req_, _h in [
    ("gdrive.list_files", "List Drive files", "List files the connected Google account has authorised.",
     {"folderId": {"type": "string", "maxLength": 128}, "nameContains": {"type": "string", "maxLength": 200},
      "pageSize": {"type": "integer", "minimum": 1, "maximum": 100}}, [], list_files),
    ("gdrive.get_file", "Get Drive file metadata", "Retrieve metadata of one Drive file.",
     {"fileId": {"type": "string", "maxLength": 128}}, ["fileId"], get_file),
    ("gdrive.read_file", "Read Drive document", "Read the text of a Google Doc/Sheet/Slides or a text file.",
     {"fileId": {"type": "string", "maxLength": 128}}, ["fileId"], read_file),
]:
    register_tool(ToolSpec(
        key=_key, name=_name, description=_desc, category="google_drive", version="1.0.0", provider="google_drive",
        input_schema={"type": "object", "additionalProperties": False, "required": _req_, "properties": _props},
        settings_schema={"type": "object", "properties": {"allowedFolderIds": {"type": "array", "items": {"type": "string"}}}},
        validate_settings=_validate_settings, retry=RetryPolicy(max_attempts=2), handler=_h,
        docs="Read-only. Access is bounded by the OAuth scopes granted (drive.readonly) and, optionally, the "
        "agent's allowedFolderIds (direct parent folders only).",
    ))
