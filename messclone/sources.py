"""Dựng lại các đoạn chat thành file văn bản để làm nguồn cho NotebookLM."""
import glob, json, os, re, time
from collections import defaultdict

MAX_SOURCES = 45  # NotebookLM free cho 50 nguồn/notebook, chừa chỗ cho file "về tôi"


def rebuild(pairs):
    """Các cặp (context -> reply) liên tiếp của 1 đoạn chat -> hội thoại liền mạch, bỏ phần lặp."""
    lines, real, month, day = [], [], None, None  # real: chỉ các dòng hội thoại (không tính mốc) để dò phần lặp
    for p in pairs:
        ctx = p["context"]
        if real and real[-1] in ctx:
            new = ctx[len(ctx) - ctx[::-1].index(real[-1]):]
        else:
            k = min(len(ctx), len(real))
            while k and ctx[:k] != real[-k:]:
                k -= 1
            new = ctx[k:]
        if p.get("ts"):  # mốc tháng + mốc ngày, để NotebookLM ghi đúng chuyện xảy ra hôm nào
            lt = time.localtime(p["ts"] / 1000)
            m = time.strftime("%m/%Y", lt)
            if m != month:
                lines.append(f"--- tháng {m} ---")
                month = m
            d = time.strftime("%d/%m/%Y", lt)
            if d != day:
                lines.append(f"--- ngày {d} ---")
                day = d
        new = new + ["TÔI: " + " / ".join(p["reply"])]
        lines += new
        real += new
    return lines


MONTH_RE = re.compile(r"^--- tháng (\d\d)/(\d{4}) ---$")


def _periods(lines):
    """Cắt hội thoại thành từng nửa năm theo mốc tháng -> [(từ 'YYYY-MM', tới 'YYYY-MM', dòng)]."""
    out, cur, key, first, last = [], [], None, None, None
    for l in lines:
        m = MONTH_RE.match(l)
        if m:
            ym = f"{m.group(2)}-{m.group(1)}"
            k = (m.group(2), int(m.group(1)) > 6)
            if key is not None and k != key and cur:
                out.append((first, last, cur))
                cur, first = [], None
            key, last = k, ym
            first = first or ym
        cur.append(l)
    if cur:
        out.append((first or "", last or "", cur))
    return out


def build(pairs_path, out_dir, about_text, name, min_kb=350):
    """Mỗi đoạn chat cắt theo nửa năm rồi gói thành file ~vài trăm KB, tên file ghi khoảng thời gian.
    File nhỏ + tên rõ giúp NotebookLM tìm đúng đoạn và biết chuyện lúc nào; vẫn giữ dưới 45 nguồn."""
    threads = defaultdict(list)
    with open(pairs_path, encoding="utf-8") as f:
        for line in f:
            p = json.loads(line)
            threads[p.get("thread")].append(p)

    blocks = []  # (kind, thread, từ, tới, tiêu đề, văn bản)
    for tid, ps in sorted(threads.items(), key=lambda kv: -len(kv[1])):  # đoạn nhiều tin trước
        g = ps[0].get("group") or ""
        kind = "nhom" if g else "rieng"
        base = f"Nhóm chat: {g}" if g else f"Chat riêng #{tid} (BẠN = người kia)"
        for a, b, ls in _periods(rebuild(ps)):
            when = f", {a[5:]}/{a[:4]} tới {b[5:]}/{b[:4]}" if a else ""
            blocks.append((kind, tid, a, b, base + when, "\n".join(ls)))

    total = sum(len(b[5].encode("utf-8")) for b in blocks)
    target = max(min_kb * 1024, total // (MAX_SOURCES - 2) + 1)

    def pack(target):
        files = []
        for kind in ("rieng", "nhom"):
            cur, size = [], 0
            for blk in (b for b in blocks if b[0] == kind):
                n = len(blk[5].encode("utf-8"))
                if size + n > target and cur:
                    files.append((kind, cur))
                    cur, size = [], 0
                cur.append(blk)
                size += n
            if cur:
                files.append((kind, cur))
        return files

    files = pack(target)
    while len(files) > MAX_SOURCES:
        target = int(target * 1.25)
        files = pack(target)

    os.makedirs(out_dir, exist_ok=True)
    for old in glob.glob(os.path.join(out_dir, "*")):
        os.remove(old)
    head = (f"Tin nhắn Messenger thật của {name}. Dòng 'TÔI:' là {name} nói, các tin liền nhau ngăn bằng ' / '. "
            "Tên người khác đã được ẩn danh (NgườiN). '(... một lúc sau ...)' = cách nhau lâu. "
            "'--- tháng MM/YYYY ---' và '--- ngày DD/MM/YYYY ---' là mốc thời gian của các tin ngay sau nó.\n")
    counts = defaultdict(int)
    for kind, blks in files:
        counts[kind] += 1
        months = sorted(m for b in blks for m in (b[2], b[3]) if m)
        span = f"_{months[0]}_{months[-1]}" if months else ""
        with open(os.path.join(out_dir, f"chat_{kind}_{counts[kind]:02d}{span}.txt"), "w", encoding="utf-8") as f:
            f.write(head + "".join(f"\n\n===== {b[4]} =====\n{b[5]}" for b in blks))
    with open(os.path.join(out_dir, "00_ve_toi.md"), "w", encoding="utf-8") as f:
        f.write(about_text)
    return sorted(glob.glob(os.path.join(out_dir, "*")))
