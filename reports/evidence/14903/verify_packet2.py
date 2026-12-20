import csv, hashlib, json, pathlib
packet = pathlib.Path("reports/evidence/14903/packet2-review.csv")
manifest = json.loads(pathlib.Path("reports/evidence/14903/manifest.json").read_text(encoding="utf-8"))
ids = []
with open(packet, encoding="utf-8") as f:
    r = csv.DictReader(f)
    for row in r:
        ids.append(row["target_id"])
assert len(ids)==124
assert ids==sorted(ids)
h = hashlib.sha256(",".join(ids).encode()).hexdigest()
assert h==manifest["ids_sha256"]
print("OK 14903", h)
