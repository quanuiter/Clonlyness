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


def periods(tl, max_n=MAX_PERIODS):
    """Gộp các nửa năm có tin thành tối đa max_n giai đoạn, ưu tiên gộp những nửa năm ít tin nằm cạnh nhau."""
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


def questions(name, partner, ps):
    rules = ("Chỉ dựa vào tin nhắn trong nguồn, không suy đoán, không bịa; chuyện không chắc thì bỏ qua. "
             "Viết tiếng Việt, gạch đầu dòng ngắn, khoảng 150 đến 220 chữ, ghi tháng khi nhắc sự kiện. "
             "Tên người khác trong nguồn đã ẩn danh (NgườiN), cứ giữ nguyên.")
    qs = []
    for p in ps:
        when = f"từ {_vn(p['from'])} đến {_vn(p['to'])}"
        if partner:
            q = (f"Trong nguồn, dòng 'TÔI:' là {name}, dòng 'BẠN:' là {partner}. Mô tả mối quan hệ của hai người {when}: "
                 f"hay nói chuyện gì; chuyện đáng nhớ đã xảy ra; mức thân và cách nói chuyện (xưng hô, biệt danh, câu đùa riêng); "
                 f"kèo hẹn, việc giúp đỡ nhau; chuyện riêng và tâm trạng {name} kể. {rules}")
        else:
            q = (f"Trong nguồn, dòng 'TÔI:' là {name}. Mô tả đời sống của {name} {when}: đang học hay làm gì, bận chuyện gì, "
                 f"chơi với những nhóm nào (dùng tên nhóm chat nếu có), sở thích, chuyện đáng nhớ, tâm trạng. {rules}")
        qs.append((q, _in_period(p)))
    if partner:
        q = (f"Dòng 'TÔI:' là {name}, dòng 'BẠN:' là {partner}. Tóm tắt toàn bộ mối quan hệ của hai người: quen nhau từ khi nào, "
             f"kiểu quan hệ (bạn học, bạn thân, đồng nghiệp...), thân tới mức nào, cách nói chuyện đặc trưng, chủ đề chung, "
             f"biệt danh và câu đùa riêng, những chuyện quan trọng nhất. Chỉ dựa vào nguồn, 120 đến 180 chữ, gạch đầu dòng.")
    else:
        q = (f"Dòng 'TÔI:' là {name}. Tóm tắt {name} là người thế nào qua tin nhắn: đang ở giai đoạn nào của cuộc sống, học/làm gì, "
             f"sở thích, tính cách khi nhắn tin, những nhóm bạn chính, những chuyện quan trọng nhất theo thời gian. "
             f"Chỉ dựa vào nguồn, 120 đến 180 chữ, gạch đầu dòng.")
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
