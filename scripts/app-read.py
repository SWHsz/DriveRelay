"""Experimental one-file read diagnostic. No model turn, tool approvals or token access."""

import argparse
import hashlib
import json
import os
import signal
import subprocess
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path


class Halt(Exception):
    pass


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def verify(raw, args):
    digest = hashlib.sha256(raw).hexdigest()
    return dict(
        bytes=len(raw),
        sha256=digest,
        result="raw_verified"
        if len(raw) == args.size and digest == args.sha256
        else "changed",
    )


def run(args):
    t = time.monotonic()
    evidence = dict(calls=[], approvals=0, model_turns=0, result="unavailable")

    def timeout(*_):
        raise Halt("timeout")

    signal.signal(signal.SIGALRM, timeout)
    signal.alarm(180)
    with tempfile.TemporaryDirectory() as temp:
        cwd = Path(temp)
        proc = subprocess.Popen(
            [args.codex, "app-server", "--listen", "stdio://", "--log-dir", temp],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            cwd=cwd,
            start_new_session=True,
        )

        def send(msg):
            proc.stdin.write(json.dumps(msg).encode() + b"\n")
            proc.stdin.flush()

        def rpc(method, params):
            desc = dict(method=method)
            if "tool" in params:
                desc["tool"] = params["tool"]
            evidence["calls"].append(desc)
            index = len(evidence["calls"])
            start = time.monotonic()
            send(dict(id=index, method=method, params=params))
            while True:
                raw = proc.stdout.readline(8 * 1024 * 1024)
                if not raw:
                    raise Halt("server_closed")
                msg = json.loads(raw)
                if "method" in msg and "id" in msg:
                    evidence["approvals"] += 1
                    raise Halt("interactive_request")
                if msg.get("id") != index:
                    continue
                desc["ms"] = int(1000 * (time.monotonic() - start))
                if "error" in msg:
                    desc["error_code"] = msg["error"].get("code")
                    raise Halt("rpc_error")
                return msg["result"]

        try:
            rpc(
                "initialize",
                dict(
                    clientInfo=dict(
                        name="driverelay_read_probe",
                        title="DriveRelay",
                        version="1.0.1",
                    ),
                    capabilities=dict(experimentalApi=True),
                ),
            )
            send(dict(method="initialized"))
            thread = rpc(
                "thread/start",
                dict(
                    cwd=temp,
                    ephemeral=True,
                    sandbox="read-only",
                    approvalPolicy="never",
                ),
            )["thread"]["id"]
            apps = rpc("app/installed", dict(threadId=thread, forceRefresh=False))[
                "apps"
            ]
            drive = next(
                (
                    a
                    for a in apps
                    if a.get("runtimeName") in ("Google Drive", "google_drive")
                ),
                None,
            )
            evidence["installed"] = bool(drive)
            evidence["callable"] = bool(
                drive and drive["enabled"] and drive["callable"]
            )
            params = dict(
                threadId=thread, serverName="codex_apps", detail="toolsAndAuthOnly"
            )
            if drive:
                params["connectorId"] = drive["id"]
            tools = {}
            for _ in range(8):
                response = rpc("mcpServerStatus/list", params)
                for server in response["data"]:
                    if server["name"] == "codex_apps":
                        tools.update(server["tools"])
                if not response.get("nextCursor"):
                    break
                params["cursor"] = response["nextCursor"]
            evidence["drive_tool_count"] = sum("google_drive" in name for name in tools)
            if not evidence["callable"]:
                raise Halt("drive_not_callable")

            def call(which, arguments):
                name = next(
                    (
                        prefix + which
                        for prefix in ("google_drive.", "google_drive_")
                        if prefix + which in tools
                    ),
                    None,
                )
                if name not in tools:
                    raise Halt("tool_not_exposed")
                meta = tools[name].get("_meta") or {}
                if (meta.get("connectorId") or meta.get("connector_id")) != drive[
                    "id"
                ] or not (tools[name].get("annotations") or {}).get("readOnlyHint"):
                    raise Halt("unauthorized_tool")
                props = tools[name]["inputSchema"].get("properties", {})
                if not set(arguments) <= set(props):
                    raise Halt("incompatible_tool_schema")
                res = rpc(
                    "mcpServer/tool/call",
                    dict(
                        threadId=thread,
                        server="codex_apps",
                        tool=name,
                        arguments=arguments,
                    ),
                )
                if res.get("isError"):
                    raise Halt("read_denied")
                doc = res.get("structuredContent")
                if not doc:
                    raise Halt("no_structured_content")
                return doc

            m = call(
                "get_file_metadata",
                dict(
                    fileId=args.file,
                    fields="id,name,parents,mimeType,size,sha256Checksum,webViewLink",
                ),
            )
            if (
                m.get("id") != args.file
                or m.get("parent_ids") != [args.parent]
                or m.get("mime_type") != "text/markdown"
            ):
                raise Halt("binding_mismatch")
            evidence["binding_verified"] = True
            if int(m["size"]) != args.size or m.get("sha256_checksum") not in (
                None,
                args.sha256,
            ):
                raise Halt("metadata_changed")
            url = m.get("display_url") or m.get("url")
            if (
                urllib.parse.urlsplit(url).hostname
                not in ("docs.google.com", "drive.google.com")
                or args.file not in url
            ):
                raise Halt("url_mismatch")
            response = call(
                "fetch", dict(url=url, download_raw_file=True, include_base64=False)
            )
            if response.get("id") not in (args.file, None):
                raise Halt("different_file")
            ref = response.get("file_uri") or {}
            location = ref.get("download_url")
            if not location:
                raise Halt("preview_only")
            uri = urllib.parse.urlsplit(location)
            if uri.scheme != "https" or not (uri.hostname or "").endswith(
                ".oaiusercontent.com"
            ):
                raise Halt("unverified_download_origin")
            download = time.monotonic()
            evidence["downloads"] = 1
            with urllib.request.build_opener(NoRedirect).open(
                location, timeout=15
            ) as f:
                raw = f.read(args.size + 1)
            evidence["download_ms"] = int((time.monotonic() - download) * 1000)
            evidence.update(verify(raw, args))
        except Halt as err:
            evidence["result"] = str(err)
        except Exception as err:
            evidence["result"] = type(err).__name__
        finally:
            signal.alarm(0)
            proc.stdin.close()
            try:
                proc.wait(timeout=4)
            except subprocess.TimeoutExpired:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
        evidence["duration_ms"] = int((time.monotonic() - t) * 1000)
        return evidence


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--codex", default=os.getenv("DRIVERELAY_CODEX", "codex"))
    for k in ("file", "parent", "sha256"):
        p.add_argument("--" + k, required=True)
    p.add_argument("--size", type=int, required=True)
    print(json.dumps(run(p.parse_args()), indent=2))
