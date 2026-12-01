"""Upload a finished document using KX Bridge's Moonraker file endpoint."""

import hashlib
import http.client
import json
import re
import uuid
from urllib.parse import urlsplit

from plotter_gcode import checked_gcode


def upload(url, data, api_key="", *, label=""):
    checked_gcode(data)
    target = urlsplit(url.strip())
    if (target.scheme not in {"http", "https"} or not target.hostname or target.username is not None
            or target.query or target.fragment):
        raise ValueError("Введите адрес KX Bridge, например http://kx-bridge.local:7125.")
    if label and not re.fullmatch(r"\d+-sheet-\d+-(?:pen|pencil)", label):
        raise ValueError("Недопустимое имя прохода плоттера.")
    prefix_name = f"scrawler-{label}" if label else "scrawler"
    filename = f"{prefix_name}-{hashlib.sha256(data).hexdigest()[:12]}.gcode"
    boundary = uuid.uuid4().hex
    prefix = (f'--{boundary}\r\nContent-Disposition: form-data; name="print"\r\n\r\nfalse\r\n'
              f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n'
              'Content-Type: application/octet-stream\r\n\r\n').encode("ascii")
    body = prefix + data + f"\r\n--{boundary}--\r\n".encode("ascii")
    headers = {"Content-Type": f"multipart/form-data; boundary={boundary}"}
    if api_key:
        headers["X-Api-Key"] = api_key
    connection = http.client.HTTPSConnection if target.scheme == "https" else http.client.HTTPConnection
    conn = connection(target.hostname, target.port, timeout=90)
    try:
        conn.request("POST", target.path.rstrip("/") + "/server/files/upload", body, headers)
        response = conn.getresponse()
        raw = response.read(65536)
        if not 200 <= response.status < 300:
            raise ValueError(f"KX Bridge: HTTP {response.status}. {raw.decode('utf-8', 'replace')[:250]}")
        try:
            result = json.loads(raw)["result"]
            success = result["item"]["path"] == filename and not result.get("print_started")
        except (ValueError, KeyError, TypeError):
            success = False
        if not success:
            raise ValueError("KX Bridge не подтвердил имя загруженного файла. Проверьте список файлов моста.")
        return filename
    finally:
        conn.close()
