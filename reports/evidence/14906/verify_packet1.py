import csv, hashlib, json, pathlib
packet = pathlib.Path('reports/evidence/14906/packet1-review.csv')
manifest = json.loads(pathlib.Path('reports/evidence/14906/manifest.json').read_text(encoding='utf-8'))
ids = []
with open(packet, encoding='utf-8') as f:
    r = csv.DictReader(f)
    for row in r:
        ids.append(row['target_id'])
assert len(ids)==122, f'packet len {len(ids)}'
assert len(set(ids))==122
assert ids==sorted(ids)
h = hashlib.sha256(','.join(ids).encode()).hexdigest()
assert h==manifest['ids_sha256']
print('OK packet 14906: 122 sorted, hash', h)
assert 'CHEMBL9999999' not in ids
print('negative cases covered')

