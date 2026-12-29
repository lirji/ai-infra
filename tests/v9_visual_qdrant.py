"""在临时 Qdrant 物理验证 MaxSim、页可见性和删除读回。向量为合成数据。"""

import sys
from subprocess import check_output, run
from time import monotonic, sleep
from unittest.mock import Mock
from urllib.error import URLError

sys.path.insert(0, "scripts")
from v9_visual_index import PageIndex, retrieve

cid = check_output(
    [
        "docker",
        "run",
        "-d",
        "--rm",
        "--pull=never",
        "-p",
        "127.0.0.1::6333",
        "-e",
        "QDRANT__TELEMETRY_DISABLED=true",
        "qdrant/qdrant:v1.19.2",
    ],
    text=True,
).strip()
try:
    host = check_output(["docker", "port", cid, "6333/tcp"], text=True).strip()
    index = PageIndex("http://" + host, "tenant", "gen", "space", 2)
    deadline = monotonic() + 20
    while True:
        try:
            assert index.create()
            break
        except (URLError, ConnectionError):
            if monotonic() > deadline:
                raise
            sleep(0.2)
    a = {
        "partition": "tenant",
        "generation": "gen",
        "space": "space",
        "doc": "a",
        "version": 1,
        "revision": "r1",
        "page": 1,
        "digest": "abc",
    }
    b = dict(a, doc="b")
    q = [[1, 0], [0, 1]]
    index.put(a, q, lambda p: True)
    index.put(b, [[1, 0]], lambda p: True)
    assert index.search(q, lambda: [b, a]) == [a, b]
    assert index.search(q, lambda: [b]) == [b]
    model = Mock()
    model.encode_query.return_value = q

    def read(key):
        return dict(b, allowed=True, rotation=0, box=[0, 0, 1, 1])

    assert (
        retrieve(index, model, "query", [a], lambda: [b], read)[0]["pageKey"][1] == "b"
    )
    try:
        index.search(q, iter([[a], []]).__next__)
    except ValueError:
        pass
    else:
        raise AssertionError("撤权后仍返回旧结果")
    index.delete(a)
    assert index.search(q, lambda: [b]) == [b]
    print("PASS isolated Qdrant multi-vector search, fusion, revocation and delete")
finally:
    run(["docker", "stop", cid], check=True, stdout=-3)
