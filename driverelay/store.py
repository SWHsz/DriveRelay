"""All remote I/O uses known IDs. Creation keys survive lost replies."""

import io
import sqlite3
import uuid
from pathlib import PurePosixPath

from .protocol import (
    DIR,
    DOC,
    JSON,
    MD,
    Conflict,
    Offline,
    atomic,
    check,
    docs_text,
    sha,
    update,
)


class LocalDrive:
    """Independent persistent Drive double, only selected by demo/tests."""

    def __init__(self, path):
        self.db = sqlite3.connect(path, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute(
            "create table if not exists objects(id primary key,parent,name,mime,k unique,data,private default 1,revision default 1)"
        )
        self.root = "private"

    def find(self, parent, name):
        return self.db.execute(
            "select id,k from objects where parent=? and name=?", (parent, name)
        ).fetchall()

    def create(self, parent, name, mime, key, data):
        fid = uuid.uuid4().hex
        self.db.execute(
            "insert into objects(id,parent,name,mime,k,data) values(?,?,?,?,?,?)",
            (fid, parent, name, mime, key, data),
        )
        return fid

    def read(self, id, parent, name, mime):
        r = self.db.execute("select * from objects where id=?", (id,)).fetchone()
        check(r and r["private"] == 1, "NOT_PRIVATE")
        check(r["parent"] == parent, "PARENT")
        check((r["name"], r["mime"]) == (name, mime), "NAME_MIME")
        return b"" if mime == DOC else r["data"]

    def put(self, id, data):
        self.db.execute(
            "update objects set data=?,revision=revision+1 where id=?", (data, id)
        )

    def doc(self, id):
        data, rev = self.db.execute(
            "select data,revision from objects where id=?", (id,)
        ).fetchone()
        return data, str(rev), "tab"

    def cas(self, id, rev, data):
        if not self.db.execute(
            "update objects set data=?,revision=revision+1 where id=? and revision=?",
            (data, id, int(rev)),
        ).rowcount:
            raise Conflict("REVISION_CHANGED")

    def version(self, id):
        return self.doc(id)[1]


SCOPE = "https://www.googleapis.com/auth/drive.file"


def oauth(client, token, scope=SCOPE):
    from google_auth_oauthlib.flow import InstalledAppFlow

    flow = InstalledAppFlow.from_client_secrets_file(str(client), [scope])
    creds = flow.run_local_server(port=0, access_type="offline", prompt="consent")
    check(set(creds.granted_scopes or creds.scopes) == {scope}, "SCOPE")
    atomic(token, creds.to_json().encode())


def api(token, scope, name, version):
    import httplib2
    from google.oauth2.credentials import Credentials
    from google_auth_httplib2 import AuthorizedHttp
    from googleapiclient.discovery import build

    creds = Credentials.from_authorized_user_file(str(token))
    check(set(creds.scopes or []) == {scope}, "SCOPE")
    return build(
        name,
        version,
        http=AuthorizedHttp(creds, http=httplib2.Http(timeout=10)),
        cache_discovery=False,
    )


class GoogleDrive:
    def __init__(self, token, root="root"):
        self.drive = api(token, SCOPE, "drive", "v3")
        self.docs = api(token, SCOPE, "docs", "v1")
        self.files = self.drive.files()
        self.owner = (
            self.drive.about()
            .get(fields="user(permissionId)")
            .execute()["user"]["permissionId"]
        )
        self.root = self.files.get(fileId=root, fields="id").execute()["id"]
        if root != "root":
            self.meta(self.root, None, None, DIR)

    def meta(self, id, parent, name, mime):
        m = self.files.get(
            fileId=id,
            fields="id,parents,name,mimeType,trashed,ownedByMe,owners(permissionId),permissions(id,type,role),size,sha256Checksum,version,capabilities(canEdit,canShare)",
        ).execute()
        check(
            m["id"] == id and not m["trashed"] and m["mimeType"] == mime,
            "TYPE_OR_TRASH",
        )
        check(parent is None or m.get("parents") == [parent], "PARENT")
        check(name is None or m["name"] == name, "NAME")
        check(
            m.get("ownedByMe")
            and m.get("owners") == [{"permissionId": self.owner}]
            and m.get("permissions") == [dict(id=self.owner, type="user", role="owner")]
            and m["capabilities"]["canEdit"]
            and m["capabilities"]["canShare"],
            "NOT_PRIVATE_OWNER",
        )
        return m

    def version(self, id):
        return self.files.get(fileId=id, fields="version").execute()["version"]

    def find(self, parent, name):
        # Both arguments originate in local bindings or validated ASCII path components.
        check("'" not in parent + name and "\\" not in parent + name, "QUERY")
        r = self.files.list(
            q=f"'{parent}' in parents and name='{name}' and trashed=false",
            fields="nextPageToken,incompleteSearch,files(id,appProperties)",
            spaces="drive",
        ).execute()
        check(not r.get("nextPageToken") and not r.get("incompleteSearch"), "AMBIGUOUS")
        return [
            (v["id"], v.get("appProperties", {}).get("op")) for v in r.get("files", [])
        ]

    def media(self, data, mime):
        from googleapiclient.http import MediaIoBaseUpload

        return MediaIoBaseUpload(
            io.BytesIO(data), mimetype=mime, chunksize=262144, resumable=bool(data)
        )

    def create(self, parent, name, mime, key, data):
        body = dict(
            name=name, mimeType=mime, parents=[parent], appProperties=dict(op=key)
        )
        kw = {} if mime in (DIR, DOC) else dict(media_body=self.media(data, mime))
        return self.files.create(body=body, fields="id", **kw).execute()["id"]

    def read(self, id, parent, name, mime):
        from googleapiclient.http import MediaIoBaseDownload

        m = self.meta(id, parent, name, mime)
        if mime in (DIR, DOC):
            return b""
        check(int(m["size"]) <= 4194304, "REMOTE_SIZE")
        buf = io.BytesIO()
        download = MediaIoBaseDownload(
            buf, self.files.get_media(fileId=id), chunksize=262144
        )
        done = False
        while not done:
            _, done = download.next_chunk()
            check(buf.tell() <= 4194304, "REMOTE_SIZE")
        data = buf.getvalue()
        check(
            len(data) == int(m["size"])
            and sha(data) == m.get("sha256Checksum", sha(data)),
            "REMOTE_BYTES",
        )
        return data

    def put(self, id, data):
        self.files.update(
            fileId=id, media_body=self.media(data, MD), fields="id"
        ).execute()

    def doc(self, id):
        return docs_text(
            self.docs.get(documentId=id, includeTabsContent=True).execute()
        )

    def cas(self, id, rev, data):
        old, fresh, tab = self.doc(id)
        if fresh != rev:
            raise Conflict("REVISION_CHANGED")
        try:
            self.docs.batchUpdate(
                documentId=id, body=update(old, rev, tab, data)
            ).execute()
        except Exception as e:
            if getattr(e, "status_code", 0) in (400, 409, 412):
                raise Conflict("REVIEW_AGAIN") from None
            raise Offline("DOC_WRITE_UNKNOWN") from None
        check(self.doc(id)[0] == data, "DOC_READBACK")


def mime_of(path):
    return {".md": MD, ".json": JSON, ".csv": "text/csv"}.get(
        PurePosixPath(path).suffix, DOC if path == "CONTROL" else DIR
    )


class Objects:
    """Journal intended and acknowledged digests separately from execution state."""

    def __init__(self, db, store, project):
        self.db = db
        self.store = store
        self.project = project
        db.execute(
            "create table if not exists objects(path primary key,id unique,digest,pending)"
        )

    def row(self, path):
        return self.db.execute(
            "select id,digest,pending from objects where path=?", (path,)
        ).fetchone()

    def id(self, path):
        row = self.row(path)
        check(row and row[0], "UNBOUND")
        return row[0]

    def parts(self, path):
        if not path:
            return self.store.root, "DR-" + self.project
        parent, _, name = path.rpartition("/")
        self.read(parent)
        return self.id(parent), name

    def read(self, path):
        parent, name = self.parts(path)
        id, digest, pending = self.row(path) or (None, None, None)
        check(id, "MISSING_BINDING")
        data = self.store.read(id, parent, name, mime_of(path))
        if sha(data) not in (digest, pending):
            raise Conflict("CONTENT_CHANGED")
        return data

    def write(self, path, data=b"", mutable=False):
        parent, name = self.parts(path)
        mime = mime_of(path)
        op = sha((self.project + "/" + path).encode())
        digest = sha(data)
        row = self.row(path)
        if not row or not row[0]:
            found = self.store.find(parent, name)
            if found:
                if not row or len(found) != 1 or found[0][1] != op:
                    raise Conflict("DUPLICATE_NAME")
                fid = found[0][0]
            else:
                if row:
                    raise Conflict("CREATE_UNKNOWN")
                self.db.execute(
                    "insert into objects values(?,NULL,NULL,?)", (path, digest)
                )
                fid = self.store.create(parent, name, mime, op, data)
            self.db.execute("update objects set id=? where path=?", (fid, path))
        else:
            fid = row[0]
        old = self.store.read(fid, parent, name, mime)
        _, prev, pending = self.row(path)
        if sha(old) not in (prev, pending):
            raise Conflict("REMOTE_TAMPER")
        if data != old:
            if not mutable:
                raise Conflict("IMMUTABLE")
            self.db.execute(
                "update objects set digest=?,pending=? where path=?",
                (sha(old), digest, path),
            )
            self.store.put(fid, data)
            check(self.store.read(fid, parent, name, mime) == data, "READBACK")
        self.db.execute(
            "update objects set digest=?,pending=NULL where path=?", (digest, path)
        )
        return fid

    def control(self):
        self.read("CONTROL")
        return self.store.doc(self.id("CONTROL"))[:2]

    def submit(self, rev, data):
        self.read("CONTROL")
        self.store.cas(self.id("CONTROL"), rev, data)
        check(self.control()[0] == data, "CONTROL_RACE")
