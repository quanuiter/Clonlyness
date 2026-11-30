"""Dựng lại các đoạn chat thành file văn bản để làm nguồn cho NotebookLM."""
import glob, json, os, time
from collections import defaultdict

MAX_SOURCES = 45  # NotebookLM free cho 50 nguồn/notebook, chừa chỗ cho file "về tôi"


def rebuild(pairs):
    """Các cặp (context -> reply) liên tiếp của 1 đoạn chat -> hội thoại liền mạch, bỏ phần lặp."""
    lines, real, month = [], [], None  # real: chỉ các dòng hội thoại (không tính mốc tháng) để dò phần lặp
    for p in pairs:
        ctx = p["context"]
        if real and real[-1] in ctx:
            new = ctx[len(ctx) - ctx[::-1].index(real[-1]):]
        else:
            k = min(len(ctx), len(real))
            while k and ctx[:k] != real[-k:]:
                k -= 1
            new = ctx[k:]
        if p.get("ts"):  # mốc tháng để NotebookLM biết chuyện nào cũ, chuyện nào gần đây
            m = time.strftime("%m/%Y", time.localtime(p["ts"] / 1000))
            if m != month:
                lines.append(f"--- tháng {m} ---")
                month = m
        new = new + ["TÔI: " + " / ".join(p["reply"])]
        lines += new
        real += new
    return lines


def build(pairs_path, out_dir, about_text, name, max_mb=1.5):
    limit = int(max_mb * 1024 * 1024)
    threads = defaultdict(list)
    with open(pairs_path, encoding="utf-8") as f:
        for line in f:
            p = json.loads(line)
            threads[p.get("thread")].append(p)

    blocks = []
    for tid, ps in threads.items():
        g = ps[0].get("group") or ""
        title = f"Nhóm chat: {g}" if g else f"Chat riêng #{tid} (BẠN = người kia)"
        kind = "nhom" if g else "rieng"
        part, buf, size = 1, [], 0
        for l in rebuild(ps):
            b = len(l.encode("utf-8")) + 1
            if size + b > limit and buf:
                blocks.append((kind, f"{title} — phần {part}", "\n".join(buf)))
                part, buf, size = part + 1, [], 0
            buf.append(l)
            size += b
        if buf:
            blocks.append((kind, title + (f" — phần {part}" if part > 1 else ""), "\n".join(buf)))

    files = []
    for kind in ("rieng", "nhom"):
        cur, size = [], 0
        for _, t, txt in sorted((b for b in blocks if b[0] == kind), key=lambda b: -len(b[2])):
            s = f"\n\n===== {t} =====\n{txt}"
            n = len(s.encode("utf-8"))
            if size + n > limit and cur:
                files.append((kind, cur))
                cur, size = [], 0
            cur.append(s)
            size += n
        if cur:
            files.append((kind, cur))
    files.sort(key=lambda f: -sum(len(c) for c in f[1]))
    files = files[:MAX_SOURCES]  # quá nhiều thì bỏ phần ít tin nhất

    os.makedirs(out_dir, exist_ok=True)
    for old in glob.glob(os.path.join(out_dir, "*")):
        os.remove(old)
    head = (f"Tin nhắn Messenger thật của {name}. Dòng 'TÔI:' là {name} nói, các tin liền nhau ngăn bằng ' / '. "
            "Tên người khác đã được ẩn danh (NgườiN). '(... một lúc sau ...)' = cách nhau lâu.\n")
    counts = defaultdict(int)
    for kind, chunks in files:
        counts[kind] += 1
        with open(os.path.join(out_dir, f"chat_{kind}_{counts[kind]:02d}.txt"), "w", encoding="utf-8") as f:
            f.write(head + "".join(chunks))
    with open(os.path.join(out_dir, "00_ve_toi.md"), "w", encoding="utf-8") as f:
        f.write(about_text)
    return sorted(glob.glob(os.path.join(out_dir, "*")))
