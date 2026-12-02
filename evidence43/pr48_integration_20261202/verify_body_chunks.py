import hashlib
import json
from pathlib import Path

sections = Path(r"E:\Agent\WeChat_issue26_qa\data\literature_cache\10_1038_s41467-026-79383-y\translation\sections")
PROTOCOL = "wechat-worker-artifact-v1"

bodies = sorted(sections.glob("body_*.zh.md"))
print(f"formal section artifacts found: {len(bodies)}")
rows = []
for p in bodies:
    data = p.read_bytes()
    sha = hashlib.sha256(data).hexdigest()
    ready = p.with_name(p.name + ".worker.ready.json")
    marker = None
    if ready.is_file():
        marker = json.loads(ready.read_text(encoding="utf-8"))
    tmp = p.with_name(p.name + ".worker.tmp")
    tmp_sha = None
    if tmp.is_file():
        tb = tmp.read_bytes()
        tmp_sha = (hashlib.sha256(tb).hexdigest(), len(tb))
    ok_marker = None
    if marker:
        ok_marker = (
            marker.get("protocol") == PROTOCOL
            and marker.get("schema_version") == 1
            and marker.get("ready") is True
            and marker.get("content_sha256") == sha
            and marker.get("size_bytes") == len(data)
        )
    rows.append((p.name, len(data), sha, tmp_sha, marker, ok_marker))

for name, size, sha, tmp_sha, marker, ok in rows:
    print("=" * 100)
    print(f"{name}  size={size}  sha256={sha}")
    if tmp_sha:
        print(f"  staged tmp: size={tmp_sha[1]} sha256={tmp_sha[0]}  match={tmp_sha[0] == sha}")
    if marker:
        print(f"  marker: protocol={marker.get('protocol')} schema={marker.get('schema_version')} "
              f"ready={marker.get('ready')} role={marker.get('role')} model={marker.get('model_id')}")
        print(f"  marker input_signature={marker.get('input_signature')}")
        print(f"  marker content_sha256={marker.get('content_sha256')} size_bytes={marker.get('size_bytes')} job_id={marker.get('job_id')}")
        print(f"  MARKER_VALID={ok}")

target = sections / "body_0006_a8422ce52b.zh.md"
if target.is_file():
    d = target.read_bytes()
    s = hashlib.sha256(d).hexdigest()
    print("=" * 100)
    print(f"BODY_0006 CHECK: size={len(d)} (expect 7652), sha256={s}")
    print(f"  size_ok={len(d) == 7652}  prefix_ce20fd41={s.startswith('ce20fd41')}")