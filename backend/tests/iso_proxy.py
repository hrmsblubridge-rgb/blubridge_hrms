"""Dev-only reverse proxy for ISOLATED browser verification.
Serves the isolated CRA dev server (3001) and the isolated backend (8002) on one
origin (3002) so the browser can exercise the UI without touching production.
"""
import httpx
from fastapi import FastAPI, Request
from fastapi.responses import Response

app = FastAPI()
client = httpx.AsyncClient(timeout=120)


@app.api_route("/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"])
async def proxy(path: str, request: Request):
    target = "http://127.0.0.1:8002" if path.startswith("api/") else "http://127.0.0.1:3001"
    url = f"{target}/{path}"
    if request.url.query:
        url += f"?{request.url.query}"
    headers = {k: v for k, v in request.headers.items()
               if k.lower() not in ("host", "accept-encoding")}
    body = await request.body()
    r = await client.request(request.method, url, headers=headers, content=body)
    out = {k: v for k, v in r.headers.items()
           if k.lower() not in ("content-encoding", "content-length", "transfer-encoding")}
    return Response(content=r.content, status_code=r.status_code, headers=out)
