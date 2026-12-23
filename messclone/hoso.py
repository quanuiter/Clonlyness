"""Hồ sơ theo thời gian: số liệu tính trên máy + diễn biến từng giai đoạn do NotebookLM viết từ chính tin nhắn,
rồi TỰ KIỂM CHỨNG trên máy: mỗi chuyện phải có câu trích nguyên văn tìm thấy trong tin gốc, ngày lệch thì sửa,
không khớp thì bỏ. Hồ sơ được tách thành nhiều file theo giai đoạn để NotebookLM tìm đúng năm.

Bản sao người khác: hồ sơ mối quan hệ (chỉ từ chat riêng giữa hai người).
Bản sao chính mình: hồ sơ đời sống; nguồn để viết là "nhật ký" từng giai đoạn (tin của chính mình từ mọi đoạn chat),
up tạm lên notebook rồi xoá ngay sau khi viết xong.
"""
import bisect, json, os, re, time
from collections import Counter, defaultdict

from .sources import rebuild

SPAN_RE = re.compile(r"_(\d{4}-\d\d)_(\d{4}-\d\d)\.(txt|md)$")
DAY_RE = re.compile(r"^--- ngày (\d\d)/(\d\d)/(\d{4}) ---$")
MONTH_RE = re.compile(r"^--- tháng (\d\d)/(\d{4}) ---$")
MAX_PERIODS = 12           # luôn làm mức chi tiết: tối đa 12 giai đoạn (mỗi nửa năm 1 giai đoạn)
WORDS = "400 đến 650"
SUMMARY_WORDS = "350 đến 500"
DIGEST_KB = 450            # nhật ký mỗi giai đoạn (clone chính mình) tối đa ~450KB
TMP_PREFIX = "tmp_nhat_ky"
HOSO_PREFIX = "01_ho_so"


def _half(ym):
    y, m = ym.split("-")
    return f"{y}-H{1 if int(m) <= 6 else 2}"


def _half_range(h):
    y, k = h.split("-H")
    return (f"{y}-01", f"{y}-06") if k == "1" else (f"{y}-07", f"{y}-12")


def _num(x):
    return f"{x:,}".replace(",", ".")


def _vn(ym):
    y, m = ym.split("-")
    return f"{m}/{y}"


# ---------------------------------------------------------------- giai đoạn
def periods(tl, max_n=MAX_PERIODS):
    """Gộp các nửa năm có tin thành tối đa max_n giai đoạn; gộp giai đoạn cũ trước, giữ chi tiết cho gần đây."""
    vol = defaultdict(int)
    for ym, row in tl.get("months", {}).items():
        vol[_half(ym)] += row[0] + row[1]
    halves = [[h] for h in sorted(vol) if vol[h] >= 20]
    if not halves:
        return []
    size = lambda g: sum(vol[h] for h in g)
    while len(halves) > max_n:
        n = len(halves)
        i = min(range(n - 1), key=lambda i: (size(halves[i]) + size(halves[i + 1])) * (1 + 2.5 * i / n))
        halves[i:i + 2] = [halves[i] + halves[i + 1]]
    out = []
    for g in halves:
        a, b = _half_range(g[0])[0], _half_range(g[-1])[1]
        a, b = max(a, tl["first"]), min(b, tl["last"])
        out.append({"from": a, "to": b, "turns": size(g),
                    "keywords": [w for h in g for w in tl.get("keywords", {}).get(h, [])][:12]})
    return out


def _span_filter(p, prefix=None):
    def want(title):
        m = SPAN_RE.search(title)
        return bool(m) and (prefix is None or title.startswith(prefix)) and m.group(1) <= p["to"] and m.group(2) >= p["from"]
    return want


# ---------------------------------------------------------------- tin gốc có ngày (để kiểm chứng + làm nhật ký)
def dated_lines(pairs_path):
    """-> [(ngày 'YYYY-MM-DD', đoạn chat, người nói, nội dung)] dựng lại từ pairs.jsonl theo đúng thứ tự thời gian."""
    threads = defaultdict(list)
    with open(pairs_path, encoding="utf-8") as f:
        for line in f:
            p = json.loads(line)
            threads[p.get("thread")].append(p)
    out = []
    for tid, ps in threads.items():
        label = f"[{ps[0]['group']}]" if ps[0].get("group") else f"[Chat riêng #{tid}]"
        date = None
        for l in rebuild(ps):
            m = DAY_RE.match(l)
            if m:
                date = f"{m.group(3)}-{m.group(2)}-{m.group(1)}"
                continue
            if MONTH_RE.match(l) or not date:
                continue
            who, _, text = l.partition(": ")
            out.append((date, label, who, text))
    out.sort(key=lambda x: x[0])
    return out


def build_digests(lines, ps, out_dir, name):
    """Clone chính mình: mỗi giai đoạn 1 file "nhật ký" = tin của chính mình (kèm 1 câu ngữ cảnh) từ mọi đoạn chat.
    Quá dài thì giữ những ngày nhắn nhiều nhất (thường là ngày có chuyện)."""
    os.makedirs(out_dir, exist_ok=True)
    files = []
    for p in ps:
        lo, hi = p["from"] + "-01", p["to"] + "-31"
        days = defaultdict(list)
        for i, (d, label, who, text) in enumerate(lines):
            if lo <= d <= hi and who == "TÔI":
                prev = lines[i - 1] if i and lines[i - 1][1] == label and lines[i - 1][2] != "TÔI" else None
                block = (f"{label} {prev[2]}: {prev[3]}\n" if prev else "") + f"{label} TÔI: {text}"
                days[d].append(block)
        budget = DIGEST_KB * 1024
        keep = []
        for d in sorted(days, key=lambda d: -len(days[d])):  # ngày nhiều tin trước
            n = sum(len(b.encode("utf-8")) for b in days[d]) + 30
            if n > budget:
                continue
            keep.append(d)
            budget -= n
        body = "".join(f"\n--- ngày {d[8:]}/{d[5:7]}/{d[:4]} ---\n" + "\n".join(days[d]) for d in sorted(keep))
        path = os.path.join(out_dir, f"{TMP_PREFIX}_{p['from']}_{p['to']}.txt")
        with open(path, "w", encoding="utf-8") as f:
            f.write(f"Nhật ký tin nhắn của {name} từ {_vn(p['from'])} đến {_vn(p['to'])}. Dòng 'TÔI:' là {name}; "
                    "dòng khác là câu người khác nói ngay trước. [Tên nhóm] hoặc [Chat riêng #số] cho biết ở đoạn chat nào.\n" + body)
        files.append(path)
    return files


# ---------------------------------------------------------------- câu hỏi
RULES = ("Chỉ dựa vào tin nhắn trong nguồn, không suy đoán, không bịa; chuyện không chắc thì bỏ qua. "
         "Tên người khác đã ẩn danh (NgườiN), cứ giữ nguyên, không đoán tên thật. Viết tiếng Việt, cụ thể (ai, làm gì), "
         "tránh câu chung chung. "
         "Mỗi chuyện trong phần diễn biến là MỘT gạch đầu dòng, bắt đầu bằng ngày lấy từ mốc '--- ngày DD/MM/YYYY ---' ngay trước tin đó "
         "(ghi dd/mm), và BẮT BUỘC kèm một câu trích nguyên văn ngắn trong ngoặc kép (chép đúng từng chữ, không sửa chính tả) để kiểm chứng. "
         "Chỉ ghi chuyện có mốc ngày nằm trong khoảng được hỏi. Mỗi tháng tối đa 3 chuyện đáng nhớ nhất, bỏ chuyện vặt. "
         "Không thêm lý do, cảm xúc hay kết quả mà tin nhắn không nói rõ. "
         "Tin chuyển tiếp hoặc dán từ nơi khác (thông báo lớp, đề bài, bài báo) không phải lời nhờ vả hay ý kiến riêng của người gửi. "
         "Viết tắt và tiếng lóng dễ hiểu nhầm (vd 'tin' thường là môn Tin học); không chắc nghĩa thì trích nguyên văn thay vì diễn giải. ")


def questions(name, partner, ps):
    """-> [(câu hỏi, lọc tên nguồn | None)]; câu 0 là tổng quan; clone chính mình có thêm câu thông tin cá nhân ở cuối."""
    qs = []
    for p in ps:
        when = f"từ {_vn(p['from'])} đến {_vn(p['to'])}"
        if partner:
            q = (f"Trong nguồn, dòng 'TÔI:' là {name}, dòng 'BẠN:' là {partner}. Viết hồ sơ mối quan hệ của hai người {when}, "
                 f"đúng các mục sau (mục nào không có thông tin thì bỏ):\n"
                 f"Tóm tắt giai đoạn: 2 đến 3 câu.\n"
                 f"Diễn biến theo tháng: chia theo từng tháng, mỗi chuyện một gạch đầu dòng như quy định bên dưới.\n"
                 f"Chủ đề hay nói.\n"
                 f"Cách nói chuyện: xưng hô, câu cửa miệng, câu đùa riêng (kèm trích nguyên văn).\n"
                 f"Kèo hẹn và giúp đỡ nhau.\n"
                 f"Chuyện riêng, tâm trạng {name} kể.\n"
                 f"Người, nhóm, nơi chốn hay được nhắc.\n"
                 f"{RULES}Độ dài khoảng {WORDS} chữ.")
            want = _span_filter(p, "chat_")
        else:
            q = (f"Nguồn là nhật ký tin nhắn của {name}; dòng 'TÔI:' là {name}. Viết hồ sơ đời sống của {name} {when}, "
                 f"đúng các mục sau (mục nào không có thì bỏ):\n"
                 f"Tóm tắt giai đoạn: 2 đến 3 câu.\n"
                 f"Diễn biến theo tháng: chia theo từng tháng, mỗi chuyện một gạch đầu dòng như quy định bên dưới.\n"
                 f"Học hành, công việc.\n"
                 f"Các nhóm bạn và đoạn chat chính (dùng tên nhóm trong ngoặc vuông).\n"
                 f"Sở thích: game, phim, thể thao, đồ ăn...\n"
                 f"Tâm trạng, chuyện riêng.\n"
                 f"Nơi chốn, sự kiện hay được nhắc.\n"
                 f"{RULES}Độ dài khoảng {WORDS} chữ.")
            want = _span_filter(p, TMP_PREFIX)
        qs.append((q, want))
    if partner:
        q = (f"Dòng 'TÔI:' là {name}, dòng 'BẠN:' là {partner}. Viết tổng quan mối quan hệ của hai người, đúng các mục:\n"
             f"Quen nhau từ khi nào, trong bối cảnh nào.\nKiểu quan hệ và mức thân thay đổi ra sao qua các năm.\n"
             f"Cách nói chuyện đặc trưng.\nChủ đề và sở thích chung.\nNhững mốc quan trọng nhất (ghi tháng/năm).\n"
             f"Chỉ dựa vào nguồn, không bịa; câu trích (nếu có) phải chép nguyên văn trong ngoặc kép. Độ dài khoảng {SUMMARY_WORDS} chữ.")
        qs.insert(0, (q, lambda t: t.startswith("chat_")))
    else:
        q = (f"Nguồn là nhật ký tin nhắn của {name} qua nhiều năm; dòng 'TÔI:' là {name}. Viết tổng quan về {name}, đúng các mục:\n"
             f"Đang ở giai đoạn nào của cuộc sống, học/làm gì qua các năm.\nTính cách khi nhắn tin.\n"
             f"Những nhóm bạn và đoạn chat chính.\nSở thích.\nNhững mốc quan trọng nhất (ghi tháng/năm).\n"
             f"Chỉ dựa vào nguồn, không bịa; câu trích (nếu có) phải chép nguyên văn trong ngoặc kép. Độ dài khoảng {SUMMARY_WORDS} chữ.")
        qs.insert(0, (q, lambda t: t.startswith(TMP_PREFIX)))
        qs.append((f"Nguồn là nhật ký tin nhắn của {name}; dòng 'TÔI:' là {name}. Liệt kê THÔNG TIN CÁ NHÂN mà chính {name} nói ra: "
                   f"trường, ngành, lớp, năm học, quê, nơi ở, công việc, công ty, người thân, thú cưng, phương tiện, thói quen. "
                   f"Mỗi dòng một thông tin, dạng '- loại: nội dung (dd/mm/yyyy) \"câu trích nguyên văn\"'. Chỉ ghi điều {name} tự nói "
                   f"(dòng TÔI), không suy đoán; thông tin thay đổi theo thời gian (vd chuyển trường, đổi việc) thì ghi từng mốc.",
                   lambda t: t.startswith(TMP_PREFIX)))
    return qs


# ---------------------------------------------------------------- tự kiểm chứng
QUOTE_RE = re.compile(r"[\"“”«»]([^\"“”«»]{2,200})[\"“”«»]")
BULLET_RE = re.compile(r"^\s*([-*•]|\d+[.)])\s+")
DATE_RE = re.compile(r"(\*\*)?\b(\d{1,2})/(\d{1,2})(?:/(\d{4}))?\b(\*\*)?")
HEAD_RE = re.compile(r"^\s*(#{1,6}\s|\*\*[^*]+\*\*:?\s*$|[^-*•\s][^:]{0,60}:\s*$)")


def _norm(s):
    return " ".join(re.findall(r"[0-9a-zà-ỹđ]+", s.lower()))


def _tok_eq(x, y):
    """Khớp từ, cho phép viết tắt: 'r'~'rồi', 'k'~'không', 'đc'~'được' (từ ngắn <= 2 chữ là tiền tố của từ dài)."""
    return x == y or (len(x) <= 2 < len(y) and y.startswith(x[0]) and (len(x) == 1 or x[1] in y)) or \
        (len(y) <= 2 < len(x) and x.startswith(y[0]) and (len(y) == 1 or y[1] in x))


def _close(qt, longs, tt):
    """Câu trích qt có nằm gần đúng, liền một mạch trong dòng tt không. Chặt để khỏi khớp bừa trên dữ liệu lớn:
    - các từ dài (>= 3 chữ) phải có mặt đúng nguyên dạng (cho thiếu 1);
    - khớp liền mạch: tổng số từ thiếu + từ thừa xen vào <= 1 (câu >= 8 từ thì <= 2);
    - số từ khớp đúng nguyên dạng >= số từ câu trích - 2 (phần còn lại chỉ được lệch kiểu viết tắt)."""
    if len(tt) < len(qt) - 1 or sum(1 for x in longs if x in tt) < len(longs) - 1:
        return False
    budget = 2 if len(qt) >= 8 else 1
    for start in range(len(tt)):
        k = 0 if _tok_eq(tt[start], qt[0]) else 1 if len(qt) > 1 and _tok_eq(tt[start], qt[1]) else -1
        if k < 0:
            continue
        slack, exact, i = k, 0, start
        while k < len(qt) and i < len(tt) and slack <= budget:
            if _tok_eq(tt[i], qt[k]):
                exact += tt[i] == qt[k]
                k += 1
                i += 1
            elif k + 1 < len(qt) and _tok_eq(tt[i], qt[k + 1]):
                slack += 1  # câu trích có từ mà dòng gốc không có
                k += 1
            else:
                slack += 1  # dòng gốc có từ thừa xen vào
                i += 1
        if k >= len(qt) and slack <= budget and exact >= len(qt) - 2:
            return True
    return False


class Verifier:
    """Dò câu trích trong tin gốc trên máy. Chuyện không có câu trích, hoặc câu trích không khớp tin gốc, bị bỏ;
    khớp nhưng ngày lệch thì sửa sang ngày thật; rồi tự xếp lại chuyện theo đúng tháng."""

    def __init__(self, lines):
        self.lines = sorted((d, w, _norm(t)) for d, _, w, t in lines)
        self.dates = [x[0] for x in self.lines]
        self.stats = Counter()

    def find(self, quote, lo=None, hi=None):
        q = _norm(quote)
        if len(q) < 2:
            return []
        i, j = (bisect.bisect_left(self.dates, lo), bisect.bisect_right(self.dates, hi)) if lo else (0, len(self.lines))
        seg = self.lines[i:j]
        hits = [(d, w) for d, w, t in seg if q in t]
        if hits:
            return hits
        qt = q.split()
        if len(qt) < 4:  # câu quá ngắn thì không so gần đúng (dễ khớp bừa)
            return []
        longs = [w for w in qt if len(w) >= 3]
        return [(d, w) for d, w, t in seg if _close(qt, longs, t.split())]

    def fix_answer(self, text, p=None):
        lo, hi = (p["from"] + "-01", p["to"] + "-31") if p else (None, None)
        out, in_events, events = [], False, []

        def flush():
            for ym in sorted({d[:7] for d, _ in events}):
                out.append(f"* **Tháng {ym[5:]}/{ym[:4]}:**")
                out.extend(f"  * {d[8:]}/{d[5:7]}: {rest}" for d, rest in sorted(events) if d[:7] == ym)
            if events:
                out.append("")
            events.clear()

        for line in text.splitlines():
            s = line.strip()
            if HEAD_RE.match(s) and not BULLET_RE.match(line):
                if in_events:
                    flush()
                in_events = "diễn biến" in s.lower()
                out.append(line)
                continue
            quotes = QUOTE_RE.findall(line)
            is_bullet = bool(BULLET_RE.match(line))
            if in_events and p and is_bullet:
                body = BULLET_RE.sub("", line, count=1).strip()
                if re.match(r"^\**\s*tháng\s*\d{1,2}", body.lower()) and not quotes:
                    continue  # tiêu đề tháng cũ: tự dựng lại theo ngày thật
                if not quotes:
                    self.stats["bỏ: không có câu trích"] += 1
                    continue
                hits = [self.find(q, lo, hi) for q in quotes]
                if not all(hits):
                    anywhere = all(self.find(q) for q in quotes)
                    self.stats["bỏ: ngoài khoảng thời gian" if anywhere else "bỏ: câu trích không khớp tin gốc"] += 1
                    continue
                m = DATE_RE.match(body.replace("*", ""))
                said = (int(m.group(2)), int(m.group(3))) if m else None
                cand = hits[0]
                real = [d for d, _ in cand]
                pick = next((d for d in real if said and (int(d[8:]), int(d[5:7])) == said), None)
                if not pick:
                    pick = min(real, key=lambda d: abs(int(d[5:7]) * 31 + int(d[8:]) - (said[1] * 31 + said[0]))) if said else real[0]
                    if said:
                        self.stats["sửa ngày"] += 1
                rest = re.sub(r"^\**\s*\d{1,2}/\d{1,2}(/\d{4})?\s*\**\s*[:.\-–]?\s*\**\s*", "", body)
                events.append((pick, rest))
                self.stats["giữ: đã kiểm chứng"] += 1
                continue
            if quotes and not all(self.find(q) for q in quotes):  # câu trích ở mục khác (câu đùa...) cũng phải có thật
                self.stats["bỏ: câu trích không khớp tin gốc"] += 1
                continue
            out.append(line)
        if in_events:
            flush()
        return "\n".join(out)


# ---------------------------------------------------------------- ghép + tách file
NICK_HEAD = "- Biệt danh đặt trong chat (theo thông báo của Messenger): "


def nickname_line(nicknames):
    nick = []
    for n in nicknames or []:
        if not nick or (nick[-1]["nick"], nick[-1]["target"]) != (n["nick"], n["target"]):
            nick.append(n)
    return NICK_HEAD + "; ".join(
        f"{n['date']} {n['setter']} đặt cho {'chính mình' if n['setter'] == n['target'] else n['target']} là \"{n['nick']}\""
        for n in nick[-20:]) + "." if nick else ""


def replace_nicknames(doc, nicknames):
    """Dựng lại dòng biệt danh trong hồ sơ đã viết (không có dòng đó thì giữ nguyên)."""
    line = nickname_line(nicknames)
    return "\n".join(line if l.startswith(NICK_HEAD) else l for l in doc.split("\n") if line or not l.startswith(NICK_HEAD))


def _numbers(name, partner, tl, top_chats=None):
    months = tl.get("months", {})
    me = sum(r[0] for r in months.values())
    ot = sum(r[1] for r in months.values())
    mo = sum(r[2] for r in months.values())
    oo = sum(r[3] for r in months.values())
    lines = [f"- Có tin nhắn từ {_vn(tl['first'])} tới {_vn(tl['last'])}; tổng {_num(me + ot)} lượt nhắn"
             + (f", {name} chiếm {100 * me // max(1, me + ot)}%." if partner else ".")]
    if partner and mo + oo:
        lines.append(f"- Ai hay mở chuyện trước (sau khi im hơn 3 tiếng): {name} {100 * mo // (mo + oo)}%, {partner} {100 * oo // (mo + oo)}%.")
    by_year = defaultdict(lambda: [0, 0])
    for ym, r in months.items():
        by_year[ym[:4]][0] += r[0]
        by_year[ym[:4]][1] += r[1]
    lines.append("- Theo năm: " + "; ".join(f"{y}: {_num(a + b)} lượt" for y, (a, b) in sorted(by_year.items())) + ".")
    nick = nickname_line(tl.get("_nicknames"))
    if nick:
        lines.append(nick)
    words = {"dày": "nhắn rất dày", "đều": "nhắn đều", "thưa": "nhắn thưa", "im": "gần như không nhắn"}
    ph = [p for p in tl.get("phases", []) if p["kind"] != "đều" or p["turns"] > tl.get("median_turns", 0) * 3]
    if ph:
        lines.append("- Các giai đoạn: " + "; ".join(
            f"{_vn(p['from'])}" + (f" tới {_vn(p['to'])}" if p["to"] != p["from"] else "") + f" {words[p['kind']]}" for p in ph) + ".")
    return lines


def top_chats(lines, p, n=4):
    """Clone chính mình: mỗi giai đoạn chat nhiều nhất ở những đoạn chat nào (số liệu thật, trên máy)."""
    lo, hi = p["from"] + "-01", p["to"] + "-31"
    c = Counter(label for d, label, who, _ in lines if lo <= d <= hi and who == "TÔI")
    return [f"{label} {_num(k)} tin" for label, k in c.most_common(n)]


def _clean(a):
    keep = [l for l in (a or "").splitlines()
            if not re.match(r"^\s*(💬|Bạn có muốn|Nếu bạn muốn|Bạn muốn tìm hiểu|Hãy cho tôi biết)", l)
            and not re.match(r"^\s*(#+\s*)?(Hồ sơ|Mối quan hệ giữa|Đời sống của).{0,90}:?\s*$", l)]
    return "\n".join(keep).strip()


MISSING = ("(Chưa viết được phần này vì hết lượt chat NotebookLM. Bấm \"Viết tiếp\" ở mục Hồ sơ để viết phần còn thiếu; "
           "phần đã viết được giữ nguyên.)")
_BAD_RE = re.compile(r"\(Không viết được phần này|\(Chưa viết được phần này")


def _key(p):
    return f"{p['from']}_{p['to']}"


def parse_existing(doc):
    """Đọc hồ sơ cũ: phần nào đã viết tử tế thì giữ (để lần sau chỉ viết tiếp phần thiếu)."""
    out = {"overview": None, "periods": {}}
    if not doc:
        return out
    m = re.search(r"## Tổng quan\s*\n(.*?)\n## Số liệu", doc, re.S)
    if m and m.group(1).strip() and not _BAD_RE.search(m.group(1)):
        out["overview"] = m.group(1).strip()
    for part in re.split(r"\n(?=### )", doc.partition("## Diễn biến theo thời gian")[2]):
        h = re.match(r"### (\d\d)/(\d{4}) tới (\d\d)/(\d{4})[^\n]*\n(.*)", part.strip(), re.S)
        if h and h.group(5).strip() and not _BAD_RE.search(h.group(5)):
            body = h.group(5).strip()
            body = re.sub(r"^Chat nhiều nhất:.*\n?", "", body)  # dòng số liệu sẽ được tính lại
            out["periods"][f"{h.group(2)}-{h.group(1)}_{h.group(4)}-{h.group(3)}"] = body.strip()
    return out


def assemble(name, partner, tl, ps, overview, sections, lines):
    """Ghép hồ sơ từ các phần đã kiểm chứng. sections[i] = None nghĩa là chưa viết được (hết lượt).
    -> (markdown, câu 'dạo này' (chỉ lấy khi giai đoạn MỚI NHẤT đã viết xong), số phần còn thiếu)."""
    title = f"Hồ sơ mối quan hệ giữa {name} và {partner}" if partner else f"Hồ sơ đời sống của {name} theo thời gian"
    out = [f"# {title}", "",
           f"Cập nhật ngày {time.strftime('%d/%m/%Y')}. Số liệu tính chính xác trên máy. Phần diễn biến do AI tóm tắt rồi được "
           "kiểm chứng tự động: mỗi chuyện có câu trích nguyên văn đã dò thấy trong tin gốc, ngày đã đối chiếu; vẫn có thể diễn giải sai, "
           "khi mâu thuẫn thì tin nhắn gốc đúng hơn hồ sơ.", "",
           "## Tổng quan", overview or MISSING, "", "## Số liệu"] + _numbers(name, partner, tl) + ["", "## Diễn biến theo thời gian"]
    missing = int(not overview)
    for p, a in zip(ps, sections):
        kw = f" (hay nhắc: {', '.join(p['keywords'][:8])})" if p["keywords"] else ""
        tc = [] if partner else top_chats(lines, p)
        extra = "\nChat nhiều nhất: " + "; ".join(tc) + "." if tc else ""
        out += ["", f"### {_vn(p['from'])} tới {_vn(p['to'])}, {_num(p['turns'])} lượt nhắn{kw}{extra}", a or MISSING]
        missing += a is None
    now = ""
    if ps and sections and sections[-1]:
        m = re.search(r"Tóm tắt giai đoạn\**:?\**\s*\n?(.+?)(\n\s*\n|\n\s*[*#-]|\Z)", sections[-1], re.S)
        if m:
            now = f"{_vn(ps[-1]['from'])} tới {_vn(ps[-1]['to'])}: " + " ".join(m.group(1).replace("*", "").split())[:400]
    return "\n".join(out).strip() + "\n", now, missing


def split_files(doc):
    """Hồ sơ -> nhiều file: tổng quan + số liệu, và mỗi giai đoạn một file có khoảng thời gian trong tên."""
    head, _, rest = doc.partition("## Diễn biến theo thời gian")
    head = re.sub(r"\((Không|Chưa) viết được phần này[^)]*\)", "", head)  # tổng quan chưa viết được thì bỏ dòng báo
    files = [(f"{HOSO_PREFIX}_tong_quan.md", head.strip() + "\n")]
    title = (head.splitlines() or ["# Hồ sơ"])[0]
    for part in re.split(r"\n(?=### )", rest):
        m = re.match(r"### (\d\d)/(\d{4}) tới (\d\d)/(\d{4})", part.strip())
        if not m or _BAD_RE.search(part):  # phần chưa viết được thì không up lên notebook
            continue
        a, b = f"{m.group(2)}-{m.group(1)}", f"{m.group(4)}-{m.group(3)}"
        files.append((f"{HOSO_PREFIX}_{a}_{b}.md", f"{title} (giai đoạn {m.group(1)}/{m.group(2)} tới {m.group(3)}/{m.group(4)})\n\n"
                      + part.strip() + "\n"))
    return files
