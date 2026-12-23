"""Lớp "hiểu nghĩa" chạy trên máy: biến câu thành vector để tìm câu NA NÁ VỀ NGHĨA (không chỉ trùng chữ).

Model: sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2 (Apache-2.0, có tiếng Việt), bản ONNX nén int8 ~113MB,
chạy bằng onnxruntime trên CPU (không cần GPU, không cần torch, không gọi API). Tải 1 lần vào data/models/.
Không tải được (mất mạng...) thì mọi chỗ dùng tự quay về tìm theo chữ (BM25) như cũ.
"""
import os, threading, urllib.request

try:
    import numpy as np
except ImportError:   # thiếu thư viện (bản đóng gói lỗi...) -> app vẫn chạy, chỉ tìm theo chữ như cũ
    np = None

REPO = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
FILES = {"model.onnx": "onnx/model_quint8_avx2.onnx", "tokenizer.json": "tokenizer.json"}
MAX_TOKENS = 128
_lock = threading.Lock()
_model = None


def model_dir(data_dir):
    return os.path.join(data_dir, "models", "minilm-multilingual")


def ensure_model(data_dir, log=print):
    """Tải model nếu chưa có. -> True nếu dùng được."""
    d = model_dir(data_dir)
    os.makedirs(d, exist_ok=True)
    for local, remote in FILES.items():
        path = os.path.join(d, local)
        if os.path.exists(path) and os.path.getsize(path) > 1000:
            continue
        url = f"https://huggingface.co/{REPO}/resolve/main/{remote}"
        log(f"Đang tải model hiểu nghĩa ({local}), chỉ lần đầu...")
        tmp = path + ".part"
        try:
            with urllib.request.urlopen(url, timeout=60) as r, open(tmp, "wb") as f:
                total = int(r.headers.get("Content-Length") or 0)
                got, last = 0, -1
                while True:
                    chunk = r.read(1 << 20)
                    if not chunk:
                        break
                    f.write(chunk)
                    got += len(chunk)
                    if total and got * 10 // total != last:
                        last = got * 10 // total
                        log(f"Đang tải model hiểu nghĩa: {got >> 20}/{total >> 20} MB")
            os.replace(tmp, path)
        except Exception as e:
            if os.path.exists(tmp):
                os.remove(tmp)
            log(f"Không tải được model hiểu nghĩa ({e}); tạm tìm theo chữ như cũ")
            return False
    return True


class Cancelled(Exception):
    """Dữ liệu của bản sao đã đổi trong lúc đang tính vector."""


class Encoder:
    def __init__(self, data_dir):
        import onnxruntime as ort
        from tokenizers import Tokenizer
        d = model_dir(data_dir)
        self.tok = Tokenizer.from_file(os.path.join(d, "tokenizer.json"))
        self.tok.enable_truncation(MAX_TOKENS)
        self.tok.enable_padding()
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = max(1, (os.cpu_count() or 4) - 1)
        self.sess = ort.InferenceSession(os.path.join(d, "model.onnx"), opts, providers=["CPUExecutionProvider"])
        self.inputs = {i.name for i in self.sess.get_inputs()}

    def encode(self, texts, batch=64, log=None, stop=None):
        """-> ma trận (n, 384) float16, mỗi dòng đã chuẩn hoá độ dài = 1 (tích vô hướng = cosine)."""
        out = np.zeros((len(texts), 384), dtype=np.float16)
        order = sorted(range(len(texts)), key=lambda i: len(texts[i]))  # gom câu cùng độ dài cho nhanh
        for s in range(0, len(order), batch):
            if stop and stop():
                raise Cancelled()
            idx = order[s:s + batch]
            enc = self.tok.encode_batch([texts[i] or " " for i in idx])
            ids = np.array([e.ids for e in enc], dtype=np.int64)
            mask = np.array([e.attention_mask for e in enc], dtype=np.int64)
            feed = {"input_ids": ids, "attention_mask": mask}
            if "token_type_ids" in self.inputs:
                feed["token_type_ids"] = np.zeros_like(ids)
            h = self.sess.run(None, feed)[0]                       # (b, t, 384)
            m = mask[..., None].astype(np.float32)
            v = (h * m).sum(1) / np.maximum(m.sum(1), 1e-9)       # trung bình theo token thật
            v /= np.maximum(np.linalg.norm(v, axis=1, keepdims=True), 1e-9)
            out[idx] = v.astype(np.float16)
            if log and (s // batch) % 40 == 0:
                log(f"Đang tính vector nghĩa: {min(s + batch, len(order)):,}/{len(order):,}")
        return out


def get_encoder(data_dir, log=print):
    """Encoder dùng chung (nạp 1 lần). None nếu chưa có / không tải được model."""
    global _model
    if np is None:
        return None
    with _lock:
        if _model is None:
            if not ensure_model(data_dir, log):
                return None
            try:
                _model = Encoder(data_dir)
            except Exception as e:
                log(f"Không chạy được model hiểu nghĩa ({e}); tạm tìm theo chữ như cũ")
                return None
        return _model


def cosine(mat, vec):
    """mat (n, d) float16 đã chuẩn hoá, vec (d,) -> (n,) cosine."""
    return mat.astype(np.float32) @ vec.astype(np.float32)


# ---------------------------------------------------------------- chỉ mục nghĩa cho từng bản sao
def _ctx_text(p, n=2):
    """Tình huống của một cặp: mấy câu ngay trước câu rep (bỏ nhãn người nói cho vector tập trung vào nội dung)."""
    return " / ".join(l.split(": ", 1)[-1] for l in p["context"][-n:])


def build_memories(pairs):
    """Kho kỷ niệm, lọc theo CẤU TRÚC (không theo từ khoá): những lượt người này nói dài hơn hẳn bình thường của chính họ
    (nhiều dòng, nhiều chữ) - thường là lúc kể chuyện, tâm sự, giải thích."""
    import statistics
    words = lambda p: sum(len(l.split()) for l in p["reply"] if not l.startswith("["))
    lens = [words(p) for p in pairs] or [0]
    med = statistics.median(lens) or 1
    min_words = max(25, 4 * med)
    mem = []
    for p in pairs:
        text_lines = [l for l in p["reply"] if not l.startswith("[")]
        if len(text_lines) >= 3 and words(p) >= min_words:
            mem.append({"id": f"K{len(mem) + 1}", "pair": p["id"], "ts": p.get("ts"), "thread": p.get("thread"),
                        "context": p["context"][-2:], "text": text_lines})
    return mem


def build_index(prof_dir, data_dir, commit, log=print, stop=None):
    """Tính vector cho mọi cặp (theo tình huống) + kho kỷ niệm, lưu cạnh pairs.jsonl. -> True nếu xong.
    commit(ghi): bên gọi quyết định có cho ghi không (dữ liệu đã đổi thì bỏ). stop(): True thì dừng tính."""
    import json
    from .retrieval import load_pairs
    enc = get_encoder(data_dir, log)
    if enc is None:
        return False
    pairs = load_pairs(os.path.join(prof_dir, "pairs.jsonl"))
    # tính cho TOÀN BỘ cặp (chat lớn mất 10-20 phút, nhưng chạy ngầm, chat vẫn dùng được trong lúc đó):
    # cắt bớt thì tin cũ chỉ còn tìm theo chữ, hỏi chuyện xưa sẽ kém
    recent = pairs
    log(f"Đang tính vector nghĩa cho {len(recent):,} cặp hỏi đáp (chạy ngầm, chat vẫn dùng được trong lúc này)...")
    E = enc.encode([_ctx_text(p) for p in recent], log=log, stop=stop)
    mem = build_memories(pairs)
    log(f"Kho kỷ niệm: {len(mem):,} lần kể chuyện / tâm sự dài; đang tính vector...")
    M = enc.encode([" / ".join(m["text"]) for m in mem], stop=stop) if mem else np.zeros((0, 384), np.float16)
    write_lines = line_index_writer(prof_dir, enc, mem, stop)

    def write():
        np.save(os.path.join(prof_dir, "emb_mem.npy"), M)
        with open(os.path.join(prof_dir, "memories.jsonl"), "w", encoding="utf-8") as f:
            for m in mem:
                f.write(json.dumps(m, ensure_ascii=False) + "\n")
        write_lines()
        with open(os.path.join(prof_dir, "emb_ids.json"), "w") as f:
            json.dump([p["id"] for p in recent], f)
        np.save(os.path.join(prof_dir, "emb_ctx.npy"), E)   # ghi sau cùng: có file này nghĩa là chỉ mục đã đủ
    return commit(write)


def line_index_writer(prof_dir, enc, mem, stop=None):
    """Vector của TỪNG CÂU có nội dung trong mỗi kỷ niệm: cả đoạn dài lấy trung bình thì nhoè ý, còn chấm theo câu khớp nhất
    thì "bị bồ đá" bắt đúng đoạn có câu "tình đầu vấn vương" giữa một tràng chuyện khác. -> hàm ghi kết quả ra đĩa."""
    owner, lines = [], []
    for i, m in enumerate(mem):
        for l in m["text"]:
            if len(l.split()) >= 4:
                owner.append(i)
                lines.append(l)
    L = enc.encode(lines, stop=stop) if lines else np.zeros((0, 384), np.float16)

    def write():
        np.save(os.path.join(prof_dir, "emb_mline_owner.npy"), np.array(owner, dtype=np.int32))
        np.save(os.path.join(prof_dir, "emb_mline.npy"), L)
    return write


class ProfileIndex:
    """Chỉ mục nghĩa đã dựng của một bản sao (None nếu chưa dựng)."""

    def __init__(self, prof_dir):
        import json
        self.ok = np is not None and os.path.exists(os.path.join(prof_dir, "emb_ctx.npy"))
        if not self.ok:
            return
        self.E = np.load(os.path.join(prof_dir, "emb_ctx.npy"))
        self.row = {pid: i for i, pid in enumerate(json.load(open(os.path.join(prof_dir, "emb_ids.json"))))}
        self.M = np.load(os.path.join(prof_dir, "emb_mem.npy"))
        self.mem = [json.loads(l) for l in open(os.path.join(prof_dir, "memories.jsonl"), encoding="utf-8")]
        self.mem_by_id = {m["id"]: m for m in self.mem}
        lp = os.path.join(prof_dir, "emb_mline.npy")
        if os.path.exists(lp):
            self.L = np.load(lp)
            self.owner = np.load(os.path.join(prof_dir, "emb_mline_owner.npy"))
        else:
            self.L = None

    def memories(self, qvec, k=3, exclude=(), min_z=3.0, close=0.86):
        """Kỷ niệm gần nghĩa nhất với chuyện đang nói. Điểm = câu khớp nhất trong đoạn (chính) + cả đoạn (phụ).
        Không dùng ngưỡng cứng: so với MỨC NỀN của chính câu hỏi (câu chung chung kiểu "ăn chưa" thì đoạn nào cũng na ná),
        phải nổi hẳn lên so với đám đông mới lấy. Model vẫn tự quyết có kể hay không."""
        if not self.ok or not len(self.mem):
            return []
        # qvec có thể là nhiều vector (mỗi dòng người kia nhắn 1 vector): chấm từng cái, lấy cái nổi nhất cho mỗi đoạn
        Q = np.atleast_2d(np.asarray(qvec, dtype=np.float32))
        Z, B = [], []
        for q in Q:
            whole = cosine(self.M, q)
            if self.L is not None and len(self.L):
                best = np.full(len(self.mem), -1.0, dtype=np.float32)
                np.maximum.at(best, self.owner, cosine(self.L, q))
                best = np.where(best < 0, whole, best)
                s = 0.7 * best + 0.3 * whole
            else:
                best = s = whole
            Z.append((s - s.mean()) / (s.std() or 1.0))
            B.append(best)
        zs, best = np.max(Z, axis=0), np.max(B, axis=0)
        out, spots = [], set()
        for i in np.argsort(-zs):
            z = float(zs[i])
            if z < min(min_z, 2.0) or len(out) >= k:
                break
            if z < min_z and best[i] < close:   # hơi nổi thôi thì phải có một câu thật sát ý mới lấy
                continue
            m = self.mem[int(i)]
            spot = (m.get("thread"), (m.get("ts") or 0) // (86400000 * 30))   # mỗi cuộc chat / tháng một đoạn cho đa dạng
            if m["id"] in exclude or spot in spots:
                continue
            spots.add(spot)
            out.append(dict(m, sim=round(z, 1)))
        return out
