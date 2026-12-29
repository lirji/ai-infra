"""隔离页投影。默认不载入模型，不下载权重，不连接常驻存储。"""

import math
import uuid
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener

from evidence_pilot import visual_ready
from v9_evaluation import canonical, digest, fields, integer, token
from v9_readiness import parse, require

NAMESPACE = uuid.UUID("c974358f-00bd-41ce-b07e-3c58f6d887c3")
KEYS = "partition doc version revision generation space page digest"


def matrix(rows, dim):
    """拒绝截断、非有限数和空行，统一归一化再用点积比较。"""
    integer(dim, 1, 4096)
    require(type(rows) is list and 0 < len(rows) <= 4096)
    result = []
    for row in rows:
        require(type(row) is list and len(row) == dim)
        require(all(type(x) in (float, int) and math.isfinite(x) for x in row))
        length = math.hypot(*row)
        require(length > 0 and math.isfinite(length))
        result.append([x / length for x in row])
    return result


def point_id(page):
    fields(page, KEYS)
    for k in KEYS.split():
        if k in ("version", "page"):
            integer(page[k], 1)
        else:
            token(page[k])
    return str(uuid.uuid5(NAMESPACE, canonical([page[k] for k in KEYS.split()])))


class PageIndex:
    """每次只操作一个已分配的隔离集合。禁止由调用者指定任意集合路径。"""

    def __init__(self, url, partition, generation, space, dim):
        parsed = urlsplit(url)
        require(
            parsed.hostname == "127.0.0.1"
            and parsed.scheme == "http"
            and parsed.port
            and not (
                parsed.path
                or parsed.username
                or parsed.password
                or parsed.query
                or parsed.fragment
            )
        )
        self.scope = {
            "partition": token(partition),
            "generation": token(generation),
            "space": token(space),
        }
        self.dim = integer(dim, 1, 4096)
        self.url = url + "/collections/pilot_" + digest([self.scope, self.dim])
        from urllib.request import HTTPRedirectHandler

        class LocalOnly(HTTPRedirectHandler):
            def redirect_request(self, *args):
                return None

        self.client = build_opener(ProxyHandler({}), LocalOnly())

    def api(self, method, path, body):
        req = Request(
            self.url + path,
            canonical(body).encode(),
            {"Content-Type": "application/json"},
            method=method,
        )
        with self.client.open(req, timeout=5) as r:
            result = parse(r.read(4 * 1024 * 1024))
        require(result["status"] == "ok")
        return result["result"]

    def create(self):
        return self.api(
            "PUT",
            "",
            {
                "vectors": {
                    "size": self.dim,
                    "distance": "Dot",
                    "multivector_config": {"comparator": "max_sim"},
                },
                "hnsw_config": {"m": 0},
            },
        )

    def key(self, page):
        require(all(page[k] == v for k, v in self.scope.items()))
        return point_id(page)

    def put(self, page, rows, current):
        key = self.key(page)
        vector = matrix(rows, self.dim)
        require(current(page) is True)
        res = self.api(
            "PUT",
            "/points?wait=true",
            {"points": [{"id": key, "payload": page, "vector": vector}]},
        )
        require(res["status"] == "completed")
        read = self.api(
            "POST",
            "/points",
            {"ids": [key], "with_payload": True, "with_vector": False},
        )
        require(len(read) == 1 and read[0]["payload"] == page and current(page) is True)
        return key

    def delete(self, page):
        key = self.key(page)
        res = self.api("POST", "/points/delete?wait=true", {"points": [key]})
        require(
            res["status"] == "completed"
            and not self.api("POST", "/points", {"ids": [key]})
        )

    def search(self, rows, visible):
        """读取白名单必须由受信目录生成。召回后重查整个视图，变更时丢弃结果。"""

        def snapshot():
            pages = visible()
            require(type(pages) is list and len(pages) <= 1000)
            return {self.key(p): dict(p) for p in pages}

        allowed = snapshot()
        if not allowed:
            return []
        must = [{"key": k, "match": {"value": v}} for k, v in self.scope.items()]
        must.append({"has_id": list(allowed)})
        hits = self.api(
            "POST",
            "/points/query",
            {
                "query": matrix(rows, self.dim),
                "filter": {"must": must},
                "params": {"exact": True},
                "limit": len(allowed),
                "with_payload": True,
            },
        )["points"]
        require(
            allowed == snapshot()
            and {h["id"] for h in hits} == set(allowed)
            and len(hits) == len(allowed)
        )
        for h in hits:
            require(h["payload"] == allowed[h["id"]] and math.isfinite(h["score"]))
        hits.sort(key=lambda h: (-h["score"], canonical(h["payload"])))
        return [h["payload"] for h in hits[:5]]


class LocalEncoder:
    """独立模型环境注入已审核的本地模型和处理器，禁止自动拉取。"""

    def __init__(self, model, processor, reviews, dim):
        require(visual_ready(reviews))
        self.model = model.eval()
        self.processor = processor
        self.dim = dim

    def _encode(self, batch):
        import torch

        with torch.inference_mode():
            batch = batch.to(self.model.device)
            output = self.model(**batch)
            return matrix(
                output[0][batch["attention_mask"][0].bool()].float().cpu().tolist(),
                self.dim,
            )

    def encode_query(self, text):
        return self._encode(self.processor.process_queries([text]))

    def encode_pages(self, images):
        for i, image in enumerate(images):
            require(i < 100 and max(image.size) <= 1280 and image.mode == "RGB")
            yield self._encode(self.processor.process_images([image]))


def retrieve(index, encoder, query, text_hits, visible, reread):
    """仅融合相同可见快照里的页。原页复核期间一旦发生变更，整次检索作废。"""
    from evidence_pilot import pages

    def key(p):
        return tuple(p[k] for k in ("partition", "doc", "version", "page"))

    snapshot = [dict(p) for p in visible()]
    allowed = {key(p): p["digest"] for p in snapshot}
    require(len(allowed) == len(snapshot))

    def current():
        require(snapshot == visible())
        return snapshot

    if not snapshot:
        return []
    hits = index.search(encoder.encode_query(query), current)
    result = pages(text_hits, hits, allowed, reread)
    current()
    return result
