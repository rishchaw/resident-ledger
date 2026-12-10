"""Verify a manager-only fictional scan through the regional portal, then remove it.

No credential is printed or persisted. Takes the manager token from the environment
and the base URL/unit from explicit arguments. Does not archive, reset or message tenants.
"""
import argparse
import io
import os
import sys
from uuid import uuid4
import httpx


def sample_pdf(unique):
    # A tiny valid text PDF with explicit object offsets; no external fonts or assets.
    stream = f"BT /F1 12 Tf 45 740 Td (Lease {unique[-10:]} expires on June 30, 2028.) Tj ET".encode()
    parts = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
             b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
             b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
             f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream"]
    data = io.BytesIO(b"%PDF-1.4\n")
    data.seek(0, 2)
    offsets = [0]
    for i, part in enumerate(parts, 1):
        offsets.append(data.tell())
        data.write(f"{i} 0 obj\n".encode() + part + b"\nendobj\n")
    xref = data.tell()
    data.write(b"xref\n0 6\n0000000000 65535 f \n")
    for offset in offsets[1:]:
        data.write(f"{offset:010} 00000 n \n".encode())
    data.write(f"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return data.getvalue()


def check(client, unit, token):
    endpoint = "/api/apartments/manage/documents"
    unit_url = endpoint + "/unit/" + unit
    admin = {"X-Admin-Token": token}
    def expect(response, code):
        if response.status_code != code:
            raise RuntimeError(f"Portal returned HTTP {response.status_code}; expected {code}")
        return response
    expect(client.get(endpoint), 401)
    listing = expect(client.get(unit_url, headers=admin), 200).json()
    name = "demo-" + uuid4().hex
    raw = sample_pdf(name)
    url = unit_url + "/" + listing["registered_id"] + "/upload"
    doc = expect(client.post(url, headers={**admin, "X-Document-Name": name + ".pdf", "Content-Type": "application/pdf"}, content=raw), 201).json()
    file_url = unit_url + "/file/" + doc["id"]
    question = {"unit":unit, "question":f"When does lease {name[-10:]} expire?"}
    try:
        if doc["filename"] != name + ".pdf" or doc["shared_with_tenant"]:
            raise RuntimeError("Synthetic file ownership or sharing check failed")
        if expect(client.get(file_url, headers=admin), 200).content != raw:
            raise RuntimeError("Authenticated download did not match synthetic input")
        result = expect(client.post(endpoint + "/ask", headers=admin, json=question), 200).json()
        if not any(s["id"] == doc["id"] and s["page"] == 1 and "2028" in s["quote"] for s in result["sources"]):
            raise RuntimeError("The synthetic source was missing from the answer")
    finally:
        expect(client.delete(file_url, headers=admin), 204)
    expect(client.get(file_url, headers=admin), 404)
    result = expect(client.post(endpoint + "/ask", headers=admin, json=question), 200).json()
    if any(s["id"] == doc["id"] for s in result["sources"]):
        raise RuntimeError("A removed source appeared in search")
    return "Passed private upload, byte-identical download, cited retrieval, removal and subsequent search."


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--unit", required=True)
    args = parser.parse_args()
    uri = httpx.URL(args.url)
    if uri.scheme != "https" or uri.path not in ("", "/") or uri.userinfo or uri.query or uri.fragment:
        parser.error("Supply a base HTTPS portal URL.")
    if not args.unit.isalnum():
        parser.error("Choose one unit label.")
    try:
        with httpx.Client(base_url=uri, timeout=35, follow_redirects=False, trust_env=False) as client:
            print(check(client, args.unit, os.environ["ADMIN_TOKEN"]))
    except Exception as exc:
        print("Document acceptance stopped:", str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__)
        sys.exit(1)
