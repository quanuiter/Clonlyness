"""Hồ sơ theo thời gian: số liệu tính trên máy + diễn biến từng giai đoạn do NotebookLM viết từ chính tin nhắn.

Bản sao người khác: hồ sơ mối quan hệ giữa người đó và chủ máy.
Bản sao chính mình: đời sống của mình qua các giai đoạn (đang học/làm gì, bận gì, chơi với nhóm nào).
"""
import re, time
from collections import defaultdict

SPAN_RE = re.compile(r"_(\d{4}-\d\d)_(\d{4}-\d\d)\.txt$")
MAX_PERIODS = 6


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


def periods(tl, max_n=MAX_PERIODS, level=None):
    """Gộp các nửa năm có tin thành tối đa max_n giai đoạn, ưu tiên gộp những nửa năm ít tin nằm cạnh nhau."""
    if level:
        max_n = LEVELS.get(level, LEVELS["vua"])["periods"]
    vol = defaultdict(int)
    for ym, row in tl.get("months", {}).items():
        vol[_half(ym)] += row[0] + row[1]
    halves = [[h] for h in sorted(vol) if vol[h] >= 20]
    if not halves:
        return []
    size = lambda g: sum(vol[h] for h in g)
    while len(halves) > max_n:
        # gộp cặp ít tin nhất, nhưng gộp giai đoạn gần đây "đắt" hơn: chuyện mới cần chi tiết hơn chuyện cũ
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


def _in_period(p):
    def want(title):
        m = SPAN_RE.search(title)
        return bool(m) and m.group(1) <= p["to"] and m.group(2) >= p["from"]
    return want


LEVELS = {  # mức chi tiết: số giai đoạn tối đa, độ dài mỗi giai đoạn, độ dài tổng quan
    "vua": {"periods": 6, "words": "250 đến 400", "summary": "250 đến 350"},
    "chitiet": {"periods": 12, "words": "400 đến 650", "summary": "350 đến 500"},
}


def questions(name, partner, ps, level="vua"):
    L = LEVELS.get(level, LEVELS["vua"])
    rules = ("Chỉ dựa vào tin nhắn trong nguồn, không suy đoán, không bịa; chuyện không chắc thì bỏ qua. "
             "Tên người khác đã ẩn danh (NgườiN), cứ giữ nguyên, không đoán tên thật. Viết tiếng Việt, cụ thể (ai, làm gì), "
             "tránh câu chung chung kiểu 'hai người thân thiết'. "
             "Mỗi chuyện trong phần diễn biến bắt đầu bằng ngày lấy từ mốc '--- ngày DD/MM/YYYY ---' ngay trước tin đó (ghi dd/mm), "
             "và kèm một câu trích nguyên văn ngắn trong ngoặc kép để kiểm chứng được. "
             "Chỉ ghi chuyện có mốc ngày nằm trong khoảng được hỏi; chuyện ngoài khoảng thì bỏ. "
             "Không thêm lý do, cảm xúc hay kết quả mà tin nhắn không nói rõ. "
             "Tin chuyển tiếp hoặc dán từ nơi khác (thông báo lớp, đề bài, bài báo) không phải lời nhờ vả hay ý kiến riêng của người gửi. "
             "Viết tắt và tiếng lóng dễ hiểu nhầm (vd 'tin' thường là môn Tin học); không chắc nghĩa thì trích nguyên văn thay vì diễn giải. ")
    qs = []
    for p in ps:
        when = f"từ {_vn(p['from'])} đến {_vn(p['to'])}"
        if partner:
            q = (f"Trong nguồn, dòng 'TÔI:' là {name}, dòng 'BẠN:' là {partner}. Viết hồ sơ mối quan hệ của hai người {when}, "
                 f"đúng các mục sau (mục nào không có thông tin thì bỏ):\n"
                 f"Tóm tắt giai đoạn: 2 đến 3 câu.\n"
                 f"Diễn biến theo tháng: với TỪNG tháng có tin nhắn trong giai đoạn này, 1 đến 3 gạch đầu dòng: chuyện gì xảy ra, ai kể, kết quả.\n"
                 f"Chủ đề hay nói.\n"
                 f"Cách nói chuyện: xưng hô, biệt danh, câu cửa miệng, câu đùa riêng.\n"
                 f"Kèo hẹn và giúp đỡ nhau.\n"
                 f"Chuyện riêng, tâm trạng {name} kể.\n"
                 f"Người, nhóm, nơi chốn hay được nhắc.\n"
                 f"{rules}Độ dài khoảng {L['words']} chữ.")
        else:
            q = (f"Trong nguồn, dòng 'TÔI:' là {name}. Viết hồ sơ đời sống của {name} {when}, đúng các mục sau (mục nào không có thì bỏ):\n"
                 f"Tóm tắt giai đoạn: 2 đến 3 câu.\n"
                 f"Diễn biến theo tháng: với TỪNG tháng có tin nhắn, 1 đến 3 gạch đầu dòng: chuyện gì xảy ra.\n"
                 f"Học hành, công việc.\n"
                 f"Các nhóm bạn và mối quan hệ chính (dùng tên nhóm chat nếu có).\n"
                 f"Sở thích: game, phim, thể thao, đồ ăn...\n"
                 f"Tâm trạng, chuyện riêng.\n"
                 f"Nơi chốn, sự kiện hay được nhắc.\n"
                 f"{rules}Độ dài khoảng {L['words']} chữ.")
        qs.append((q, _in_period(p)))
    if partner:
        q = (f"Dòng 'TÔI:' là {name}, dòng 'BẠN:' là {partner}. Viết tổng quan mối quan hệ của hai người, đúng các mục:\n"
             f"Quen nhau từ khi nào, trong bối cảnh nào.\nKiểu quan hệ và mức thân thay đổi ra sao qua các năm.\n"
             f"Cách nói chuyện đặc trưng (xưng hô, biệt danh, câu cửa miệng, câu đùa riêng).\nChủ đề và sở thích chung.\n"
             f"Những mốc quan trọng nhất (ghi tháng/năm).\n{rules}Độ dài khoảng {L['summary']} chữ.")
    else:
        q = (f"Dòng 'TÔI:' là {name}. Viết tổng quan về {name} qua tin nhắn, đúng các mục:\n"
             f"Đang ở giai đoạn nào của cuộc sống, học/làm gì qua các năm.\nTính cách khi nhắn tin.\n"
             f"Những nhóm bạn và người hay nói chuyện nhất.\nSở thích.\nNhững mốc quan trọng nhất (ghi tháng/năm).\n"
             f"{rules}Độ dài khoảng {L['summary']} chữ.")
    qs.insert(0, (q, None))
    return qs


def _numbers(name, partner, tl):
    months = tl.get("months", {})
    me = sum(r[0] for r in months.values())
    ot = sum(r[1] for r in months.values())
    mo = sum(r[2] for r in months.values())
    oo = sum(r[3] for r in months.values())
    other = partner or "những người khác"
    lines = [f"- Có tin nhắn từ {_vn(tl['first'])} tới {_vn(tl['last'])}; tổng {_num(me + ot)} lượt nhắn"
             + (f", {name} chiếm {100 * me // max(1, me + ot)}%." if partner else ".")]
    if partner and mo + oo:
        lines.append(f"- Ai hay mở chuyện trước (sau khi im hơn 3 tiếng): {name} {100 * mo // (mo + oo)}%, {other} {100 * oo // (mo + oo)}%.")
    by_year = defaultdict(lambda: [0, 0])
    for ym, r in months.items():
        by_year[ym[:4]][0] += r[0]
        by_year[ym[:4]][1] += r[1]
    lines.append("- Theo năm: " + "; ".join(f"{y}: {_num(a + b)} lượt" for y, (a, b) in sorted(by_year.items())) + ".")
    nick = []
    for n in tl.get("_nicknames") or []:  # bỏ lần đặt trùng liền nhau, giữ tối đa 20 lần gần nhất
        if not nick or (nick[-1]["nick"], nick[-1]["target"]) != (n["nick"], n["target"]):
            nick.append(n)
    nick = nick[-20:]
    if nick:
        lines.append("- Biệt danh đặt trong chat (theo thông báo của Messenger): " + "; ".join(
            f"{n['date']} {n['setter']} đặt cho {'chính mình' if n['setter'] == n['target'] else n['target']} là \"{n['nick']}\"" for n in nick) + ".")
    words = {"dày": "nhắn rất dày", "đều": "nhắn đều", "thưa": "nhắn thưa", "im": "gần như không nhắn"}
    ph = [p for p in tl.get("phases", []) if p["kind"] != "đều" or p["turns"] > tl.get("median_turns", 0) * 3]
    if ph:
        lines.append("- Các giai đoạn: " + "; ".join(
            f"{_vn(p['from'])}" + (f" tới {_vn(p['to'])}" if p["to"] != p["from"] else "") + f" {words[p['kind']]}" for p in ph) + ".")
    return lines


def _clean(a):
    """Bỏ đuôi kiểu trợ lý ("💬 Bạn có muốn tìm hiểu thêm...?") và dòng tiêu đề lặp lại câu hỏi."""
    keep = [l for l in (a or "").splitlines()
            if not re.match(r"^\s*(💬|Bạn có muốn|Nếu bạn muốn|Bạn muốn tìm hiểu|Hãy cho tôi biết)", l)
            and not re.match(r"^\s*(Mối quan hệ giữa|Đời sống của).{0,80}:\s*$", l)]
    return "\n".join(keep).strip()


def compose(name, partner, tl, ps, answers):
    answers = [_clean(a) for a in answers]
    title = f"Hồ sơ mối quan hệ giữa {name} và {partner}" if partner else f"Hồ sơ đời sống của {name} theo thời gian"
    out = [f"# {title}", "",
           f"Tự động tạo ngày {time.strftime('%d/%m/%Y')} từ tin nhắn (phần số liệu tính chính xác trên máy; phần diễn biến "
           "do AI tóm tắt nên có thể sai, cứ sửa trực tiếp). Dùng để bản sao biết chuyện nào đã xảy ra lúc nào.", ""]
    out += ["## Tổng quan", answers[0] if answers else "", "", "## Số liệu"] + _numbers(name, partner, tl) + ["", "## Diễn biến theo thời gian"]
    for p, a in zip(ps, answers[1:]):
        kw = f" (hay nhắc: {', '.join(p['keywords'][:8])})" if p["keywords"] else ""
        out += ["", f"### {_vn(p['from'])} tới {_vn(p['to'])}, {_num(p['turns'])} lượt nhắn{kw}", a]
    return "\n".join(out).strip() + "\n"
