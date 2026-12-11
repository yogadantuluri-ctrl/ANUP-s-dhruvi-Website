"""Keep original documents private and serve them through Flask access checks."""
import logging
import os
from urllib.parse import urlsplit

from httpx import Client, RequestError
from storage3 import SyncStorageClient
from storage3.exceptions import StorageApiError


logger = logging.getLogger(__name__)


class SourceUnavailable(RuntimeError):
    pass


class SupabaseSources:
    def __init__(self):
        url = os.environ.get("FIELDNOTES_SUPABASE_URL", "").rstrip("/")
        key = os.environ.get("FIELDNOTES_SUPABASE_KEY", "")
        bucket = os.environ.get("FIELDNOTES_STORAGE_BUCKET", "research-documents")
        if urlsplit(url).scheme != "https" or not key or not bucket:
            raise ValueError("Set FIELDNOTES_SUPABASE_URL (HTTPS) and FIELDNOTES_SUPABASE_KEY.")
        headers = {"apikey": key}
        if key.startswith("eyJ"):
            headers["Authorization"] = "Bearer " + key
        self.client = SyncStorageClient(url + "/storage/v1/", headers=headers, http_client=Client(timeout=30))
        self.bucket = bucket

    def check(self):
        try:
            bucket = self.client.get_bucket(self.bucket)
        except (RequestError, StorageApiError):
            raise SourceUnavailable("Check the Supabase credentials and private Storage bucket.") from None
        if bucket.public:
            raise SourceUnavailable("Set the Supabase Storage bucket to private before deploying.")

    def upload(self, article_id, blob):
        self._call("upload", article_id, blob, {"content-type": "application/octet-stream", "upsert": "false"})

    def download(self, article_id):
        return self._call("download", article_id)

    def delete(self, article_id):
        self._call("remove", [article_id])

    def _call(self, action, *args):
        try:
            return getattr(self.client.from_(self.bucket), action)(*args)
        except (RequestError, StorageApiError) as error:
            logger.warning("Private storage operation %s failed (%s).", action, type(error).__name__)
            raise SourceUnavailable("Document storage is temporarily unavailable.") from None
