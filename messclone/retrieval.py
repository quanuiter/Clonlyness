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


# câu nhắc tới chuyện cũ -> đừng ưu tiên tin mới, để bản sao móc được kỷ niệm đúng thời điểm
PAST_RE = re.compile(r"\b(hồi (đó|xưa|trước|ấy|cấp|lớp|nhỏ|năm|còn)|năm (ngoái|trước|kia)|ngày xưa|lâu (rồi|lắm)|dạo trước|"
                     r"(19|20)\d\d|lớp \d+|cấp [123]|nhớ (không|ko|k|hồi|lúc)|kỷ niệm|xưa)\b", re.I)
YEAR = 365 * 864e5


def fmt_pair(p, n=3):
    when = time.strftime("tháng %m/%Y", time.localtime(p["ts"] / 1000)) if p.get("ts") else ""
    head = " ".join(x for x in (f"[{when}]" if when else "", f"[{p['group']}]" if p.get("group") else "") if x)
    return (head + "\n" if head else "") + "\n".join(p["context"][-n:]) + "\n=> TÔI:\n" + "\n".join(p["reply"])


class Retriever:
    def __init__(self, pairs):
        self.pairs = pairs
        docs = []
        for p in pairs:
            last = p["context"][-1] if p["context"] else ""
            docs.append(tok(" ".join(p["context"])) + tok(last))  # câu cuối của người kia tính gấp đôi
        self.bm25 = BM25(docs)

    def search(self, text, k=8, qvec=None, index=None):
        """Ví dụ giống tình huống nhất. Có chỉ mục nghĩa thì gộp điểm theo NGHĨA (câu na ná ý) với điểm theo CHỮ (BM25).
        Người thật vừa nói kiểu bây giờ vừa nhắc chuyện cũ, nên:
        - ưu tiên nhẹ tin gần đây (giọng đổi theo năm), nhưng vẫn chừa chỗ cho tin cũ đúng ý nhất;
        - câu đang nhắc chuyện cũ ("hồi cấp 3", "năm ngoái", "2022"...) thì bỏ hẳn ưu tiên tin mới."""
        q = tok(text)
        if not q and qvec is None:
            return []
        rel = self.bm25.scores(q) if q else [0.0] * len(self.pairs)
        if qvec is not None and index is not None and getattr(index, "ok", False):
            import numpy as np
            if getattr(self, "_rows_for", None) is not index:   # map cặp -> dòng trong ma trận vector (tính 1 lần)
                self._rows = np.array([index.row.get(p["id"], -1) for p in self.pairs])
                self._rows_for = index
            sem = (index.E.astype(np.float32) @ qvec.astype(np.float32))[np.maximum(self._rows, 0)]
            sem[self._rows < 0] = 0
            top = max(rel) or 1.0
            rel = [0.45 * (r / top) + 0.55 * max(0.0, float(s)) for r, s in zip(rel, sem)]
        for i, p in enumerate(self.pairs):
            if p.get("reply_after_s", 0) <= 900:
                rel[i] *= 1.2  # rep nhanh -> chắc chắn là đang trả lời đoạn ngay trên
        past = bool(PAST_RE.search(text))
        now = time.time() * 1000
        fresh = [r * (1 if past or not p.get("ts") else 1 + 0.35 * math.exp(-(now - p["ts"]) / (2 * YEAR)))
                 for r, p in zip(rel, self.pairs)]
        out, seen = [], set()

        def overlaps(p):
            """Cùng một khúc chat với ví dụ đã chọn (cửa sổ ngữ cảnh chồng lên nhau) -> phí chỗ, bỏ."""
            rep = "TÔI: " + " / ".join(p["reply"])
            for o in out:
                if o.get("thread") != p.get("thread"):
                    continue
                if p.get("ts") and o.get("ts") and abs(p["ts"] - o["ts"]) < 20 * 60 * 1000:
                    return True
                if rep in o["context"] or "TÔI: " + " / ".join(o["reply"]) in p["context"]:
                    return True
            return False

        def take(scores, limit):
            for i in sorted(range(len(scores)), key=lambda i: -scores[i]):
                if len(out) >= limit:
                    return
                key = " / ".join(self.pairs[i]["reply"])
                if scores[i] <= 0 or key in seen or overlaps(self.pairs[i]):
                    continue
                seen.add(key)
                out.append(self.pairs[i])

        take(fresh, max(1, k - 2))  # phần lớn: đúng ý + hơi ưu tiên gần đây
        take(rel, k)                # 2 chỗ cuối: đúng ý nhất, cũ mới gì cũng được
        out.sort(key=lambda p: p.get("ts") or 0)  # xếp theo thời gian cho model thấy giọng đổi dần
        return out
