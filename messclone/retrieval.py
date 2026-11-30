"""Tìm vài lần mình từng rep trong tình huống giống bây giờ (BM25, chạy trên máy, không cần mạng)."""
import json, math, re, time
from collections import Counter

TOKEN_RE = re.compile(r"[\wÀ-ỹ]+", re.U)


def tok(s):
    return [w.lower() for w in TOKEN_RE.findall(s)]


def load_pairs(path):
    pairs = []
    with open(path, encoding="utf-8") as f:
        for i, line in enumerate(f):
            p = json.loads(line)
            p["id"] = i
            p["reply"] = [l for l in p["reply"] if not l.startswith("/")]  # lệnh bot kiểu /help
            if p["reply"] and not all(l.startswith("[") for l in p["reply"]):  # bỏ cặp chỉ gửi ảnh/sticker
                pairs.append(p)
    return pairs


class BM25:
    def __init__(self, docs, k1=1.4, b=0.75):
        self.docs = [Counter(d) for d in docs]
        self.lens = [len(d) for d in docs]
        self.avg = sum(self.lens) / max(1, len(self.lens))
        df = Counter(w for d in self.docs for w in d)
        n = len(docs)
        self.idf = {w: math.log(1 + (n - c + 0.5) / (c + 0.5)) for w, c in df.items()}
        self.k1, self.b = k1, b

    def scores(self, query):
        q = set(query)
        out = []
        for d, L in zip(self.docs, self.lens):
            s = 0.0
            for w in q:
                f = d.get(w)
                if f:
                    s += self.idf[w] * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * L / self.avg))
            out.append(s)
        return out


def fmt_pair(p, n=3):
    head = f"[{p['group']}]\n" if p.get("group") else ""
    return head + "\n".join(p["context"][-n:]) + "\n=> TÔI:\n" + "\n".join(p["reply"])


class Retriever:
    def __init__(self, pairs):
        self.pairs = pairs
        docs = []
        for p in pairs:
            last = p["context"][-1] if p["context"] else ""
            docs.append(tok(" ".join(p["context"])) + tok(last))  # câu cuối của người kia tính gấp đôi
        self.bm25 = BM25(docs)

    def search(self, text, k=8):
        q = tok(text)
        if not q:
            return []
        sc = self.bm25.scores(q)
        now = time.time() * 1000
        for i, p in enumerate(self.pairs):
            if p.get("reply_after_s", 0) <= 900:
                sc[i] *= 1.2  # rep nhanh -> chắc chắn là đang trả lời đoạn ngay trên
            if p.get("ts"):  # giọng và chuyện đời thay đổi theo năm -> ưu tiên tin gần đây (tin 1 năm trước còn ~x1.3, 5 năm ~x1)
                sc[i] *= 1 + 0.6 * math.exp(-(now - p["ts"]) / (365 * 864e5 * 1.5))
        out, seen = [], set()
        for i in sorted(range(len(sc)), key=lambda i: -sc[i]):
            key = " / ".join(self.pairs[i]["reply"])
            if sc[i] <= 0 or key in seen:
                continue
            seen.add(key)
            out.append(self.pairs[i])
            if len(out) >= k:
                break
        return out
