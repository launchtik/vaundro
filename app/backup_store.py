"""The S3 side of backups: signed requests to Cloudflare R2 or any S3-compatible bucket.

Standard library only, and Python 3.9 compatible, on purpose: the restore script (app/restore.py) imports it on
the operator's own computer, where Vaundro and its packages may not be installed (docs/backups.md).
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

TIMEOUT = 600   # seconds for one HTTP request to the storage


class BackupError(Exception):
    pass


def _quote(s: str) -> str:
    return urllib.parse.quote(s, safe="-_.~")


def sign(method: str, url: str, headers: dict, *, access_key_id: str, secret: str, region: str = "auto",
         payload_hash: str = "UNSIGNED-PAYLOAD", when: Optional[datetime] = None) -> dict:
    """Headers for one AWS Signature Version 4 request: the given ones plus Host, X-Amz-Date,
    X-Amz-Content-Sha256 and Authorization."""
    when = when or datetime.now(timezone.utc)
    amz_date, day = when.strftime("%Y%m%dT%H%M%SZ"), when.strftime("%Y%m%d")
    region, service = region or "auto", "s3"
    parts = urllib.parse.urlsplit(url)
    path = "/".join(_quote(urllib.parse.unquote(seg)) for seg in (parts.path or "/").split("/"))
    query = "&".join(f"{_quote(k)}={_quote(v)}" for k, v in
                     sorted(urllib.parse.parse_qsl(parts.query, keep_blank_values=True)))
    out = {**headers, "Host": parts.netloc, "X-Amz-Date": amz_date, "X-Amz-Content-Sha256": payload_hash}
    canon = {k.lower(): " ".join(str(v).split()) for k, v in out.items()}
    signed = ";".join(sorted(canon))
    request = "\n".join([method, path, query, *(f"{k}:{canon[k]}" for k in sorted(canon)), "", signed, payload_hash])
    scope = f"{day}/{region}/{service}/aws4_request"
    to_sign = "\n".join(["AWS4-HMAC-SHA256", amz_date, scope, hashlib.sha256(request.encode()).hexdigest()])
    key = ("AWS4" + secret).encode()
    for part in (day, region, service, "aws4_request"):
        key = hmac.new(key, part.encode(), hashlib.sha256).digest()
    signature = hmac.new(key, to_sign.encode(), hashlib.sha256).hexdigest()
    out["Authorization"] = (f"AWS4-HMAC-SHA256 Credential={access_key_id}/{scope}, "
                            f"SignedHeaders={signed}, Signature={signature}")
    return out


def local_http(url: str) -> bool:
    """Plain http is allowed only to this machine (a local MinIO, or the tests)."""
    return urllib.parse.urlsplit(url).hostname in ("localhost", "127.0.0.1", "::1") and url.startswith("http://")


@dataclass
class Bucket:
    endpoint: str
    bucket: str
    access_key_id: str
    secret_access_key: str
    region: str = "auto"
    prefix: str = ""

    @classmethod
    def from_env(cls, env=None) -> "Bucket":
        """The BACKUP_S3_* variables, as on the server. For the restore script on your own computer."""
        env = os.environ if env is None else env
        need = ("BACKUP_S3_ENDPOINT", "BACKUP_S3_BUCKET", "BACKUP_S3_ACCESS_KEY_ID", "BACKUP_S3_SECRET_ACCESS_KEY")
        missing = [n for n in need if not env.get(n)]
        if missing:
            raise BackupError("set " + ", ".join(missing) + " to download from the bucket, "
                              "or download the files yourself and pass --file")
        return cls(env["BACKUP_S3_ENDPOINT"], env["BACKUP_S3_BUCKET"], env["BACKUP_S3_ACCESS_KEY_ID"],
                   env["BACKUP_S3_SECRET_ACCESS_KEY"], env.get("BACKUP_S3_REGION") or "auto",
                   env.get("BACKUP_PREFIX") or "")

    def url(self, key: str = "", query: str = "") -> str:
        base = self.endpoint.rstrip("/") + "/" + _quote(self.bucket)
        if key:
            base += "/" + "/".join(_quote(seg) for seg in key.split("/"))
        return base + (f"?{query}" if query else "")

    def scrub(self, msg: str) -> str:
        return msg.replace(self.secret_access_key, "[secret]") if self.secret_access_key else msg

    def send(self, method: str, url: str, body=None, headers: Optional[dict] = None):
        if not (url.startswith("https://") or local_http(url)):
            raise BackupError("the storage address must start with https://")
        req = urllib.request.Request(url, data=body, method=method, headers=sign(
            method, url, headers or {}, access_key_id=self.access_key_id, secret=self.secret_access_key,
            region=self.region))
        try:
            return urllib.request.urlopen(req, timeout=TIMEOUT)
        except urllib.error.HTTPError as e:
            detail = e.read(300).decode("utf-8", "replace")
            code = re.search(r"<Code>([^<]+)</Code>", detail)
            raise BackupError(f"storage said {e.code}" + (f" ({code.group(1)})" if code else "")) from None
        except urllib.error.URLError as e:
            raise BackupError(self.scrub(f"could not reach the storage: {e.reason}")) from None

    def upload(self, path: str, key: str) -> None:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            self.send("PUT", self.url(key), body=f,
                      headers={"Content-Length": str(size), "Content-Type": "application/octet-stream"}).close()

    def list(self) -> list:
        """Every object under the prefix, newest name first: key, size, modified."""
        out, token = [], None
        while True:
            q = {"list-type": "2", "prefix": self.prefix or ""}
            if token:
                q["continuation-token"] = token
            with self.send("GET", self.url(query=urllib.parse.urlencode(q))) as r:
                root = ET.fromstring(r.read())
            ns = {"s3": root.tag.split("}")[0].strip("{")} if root.tag.startswith("{") else {}
            p = "s3:" if ns else ""
            for c in root.findall(f"{p}Contents", ns):
                out.append({"key": c.findtext(f"{p}Key", namespaces=ns),
                            "size": int(c.findtext(f"{p}Size", "0", namespaces=ns)),
                            "modified": c.findtext(f"{p}LastModified", namespaces=ns)})
            if root.findtext(f"{p}IsTruncated", namespaces=ns) != "true":
                break
            token = root.findtext(f"{p}NextContinuationToken", namespaces=ns)
        return sorted(out, key=lambda c: c["key"], reverse=True)

    def fetch(self, key: str, path: str) -> tuple:
        """Download one object to path. Returns (size, sha256 hex)."""
        n, h = 0, hashlib.sha256()
        with self.send("GET", self.url(key)) as r, open(path, "wb") as f:
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
                h.update(chunk)
                n += len(chunk)
        return n, h.hexdigest()


# --- names ------------------------------------------------------------------------------------------------------

DUMP_SUFFIX = ".dump.age"
MANIFEST_SUFFIX = ".manifest.json.age"


def manifest_key(dump_key: str) -> str:
    """vaundro-2027-01-12T180000Z.dump.age -> vaundro-2027-01-12T180000Z.manifest.json.age"""
    if not dump_key.endswith(DUMP_SUFFIX):
        raise BackupError(f"{dump_key} is not a database copy (its name should end in {DUMP_SUFFIX})")
    return dump_key[: -len(DUMP_SUFFIX)] + MANIFEST_SUFFIX


def copies(objects: list) -> list:
    """The database copies among a bucket listing, newest first, each with has_manifest."""
    names = {o["key"] for o in objects}
    return [{**o, "has_manifest": manifest_key(o["key"]) in names}
            for o in objects if o["key"].endswith(DUMP_SUFFIX)]


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()
