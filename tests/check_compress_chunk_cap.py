# Server-side compress-upload chunk cap check (40 MB) - no Cloudinary upload performed
import os, base64, uuid, requests
B = os.environ["REACT_APP_BACKEND_URL"].rstrip("/")
tok = requests.post(f"{B}/api/auth/login", json={"username": "admin", "password": "pass123"}).json()["token"]
H = {"Authorization": f"Bearer {tok}"}
uid = str(uuid.uuid4())
chunk = base64.b64encode(os.urandom(3 * 1024 * 1024)).decode()
for i in range(14):  # 14 * 3 MB = 42 MB
    r = requests.post(f"{B}/api/documents/compress-upload/chunk", json={"upload_id": uid, "chunk_index": i, "data": chunk}, headers=H, timeout=60)
    print(i, r.status_code, r.text[:120])
    if r.status_code != 200:
        break
# confirm the part file was purged after 413
r = requests.post(f"{B}/api/documents/compress-upload/finish", json={"upload_id": uid, "file_name": "TESTDOC_x.pdf"}, headers=H, timeout=60)
print("finish after cap:", r.status_code, r.text[:120])
