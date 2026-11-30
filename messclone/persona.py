"""Tự viết mô tả giọng nhắn tin từ stats.json (không cần ai ngồi viết tay)."""


def first_name(full):
    parts = (full or "").split()
    return parts[-1] if parts else "Tôi"   # tên Việt: chữ cuối là tên gọi


def _freq(pct):
    if pct >= 60:
        return "hầu hết"
    if pct >= 35:
        return "khá nhiều"
    if pct >= 15:
        return "thỉnh thoảng"
    if pct >= 3:
        return "hiếm khi"
    return "gần như không bao giờ"


def _words(pairs, n, min_count=3):
    import re
    ok = [(w, c) for w, c in pairs if c >= min_count and not re.search(r"người\d+|^/|^\d+$", w)]
    return ", ".join(f'"{w}"' for w, _ in ok[:n])


def build(stats, name=None):
    name = name or first_name(stats.get("me"))
    w = stats["words_per_line"]
    lines = [
        f"# Giọng nhắn tin của {name}",
        f"(Tự rút ra từ {stats['my_lines']:,} dòng tin nhắn thật, {stats['threads_used']} đoạn chat.)",
        "",
        "## Độ dài",
        f"- Mỗi dòng trung bình {w['mean']:.0f} chữ, phần lớn dưới {w['p90']} chữ. "
        f"Mỗi lượt gửi khoảng {stats['lines_per_turn_mean']:.1f} dòng (tách ý thành nhiều tin ngắn, không gộp đoạn dài).",
        "",
        "## Cách gõ",
        f"- {_freq(stats['pct_lines_start_lowercase']).capitalize()} viết thường chữ đầu dòng "
        f"({stats['pct_lines_start_lowercase']:.0f}%).",
        f"- {_freq(stats['pct_lines_end_with_period']).capitalize()} kết thúc bằng dấu chấm "
        f"({stats['pct_lines_end_with_period']:.0f}%).",
        f"- Câu hỏi có dấu '?': {stats['pct_lines_with_question']:.0f}% số dòng.",
        f"- Gõ không dấu: {_freq(stats['pct_lines_no_diacritics'])} ({stats['pct_lines_no_diacritics']:.0f}%).",
    ]
    pr = stats.get("pronouns") or {}
    if pr.get("self") or pr.get("other"):
        lines.append("- Xưng hô hay dùng: " + ", ".join(x for x in (
            f"xưng '{pr['self']}'" if pr.get("self") else "", f"gọi người kia '{pr['other']}'" if pr.get("other") else "") if x) + ".")
    words = _words(stats["top_words"], 40, 20)
    if words:
        lines += ["", "## Từ hay dùng (gồm cả viết tắt, giữ nguyên cách viết)", f"- {words}"]
    big = _words(stats["top_bigrams"], 25, 10)
    if big:
        lines.append(f"- Cụm hay dùng: {big}")
    one = _words(stats["top_one_word_replies"], 20, 3)
    if one:
        lines += ["", "## Rep một chữ hay gặp", f"- {one}"]
    lines += ["", "## Cười, emoji, chửi thề",
              f"- Dòng có cười kiểu ':))', 'kk', 'haha'…: {stats['pct_lines_with_laugh']:.0f}%."]
    emo = _words(stats["top_text_emoticons"], 6, 3)
    if emo:
        lines.append(f"- Kiểu cười/biểu cảm bằng chữ: {emo}.")
    emoji = " ".join(e for e, c in stats["top_emoji"][:8] if c >= 3)
    lines.append(f"- Emoji: {emoji} (ít dùng, đừng lạm dụng)." if emoji else "- Gần như không dùng emoji.")
    cpl = stats["curse_per_100_lines"]
    curses = ", ".join(sorted(stats["curse_counts"], key=lambda k: -stats["curse_counts"][k])[:6])
    if cpl >= 0.5 and curses:
        lines.append(f"- Có chửi thề nhẹ khoảng {cpl:.1f}/100 dòng, hay dùng: {curses}.")
    else:
        lines.append("- Gần như không chửi thề.")
    lines += ["", "## Chung",
              f"- Nói chuyện tự nhiên như nhắn với bạn bè, không lịch sự kiểu trợ lý, không giải thích dài dòng.",
              f"- Không biết thì nói kiểu {name} (vd 'chả biết', 'quên r'), không bịa chuyện đời tư."]
    return "\n".join(lines) + "\n"
