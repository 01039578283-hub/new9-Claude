"""Make the existing locality, registration and grade records usable as navigation."""
from collections import Counter
from html import escape, unescape
import json
import re
import struct
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree as ET

from home_examples import EXAMPLES, NOTEBOOK
from local_facts import dates
from route_guide import data

DAY = "2026-12-29"
DIRECTORY = "/전국학원/와와학습코칭센터/"
INK = ("color:#244e70;text-decoration:underline;text-underline-offset:3px;overflow-wrap:anywhere;"
       "display:inline-block;max-width:100%;box-sizing:border-box;line-height:1.55")
GRADE = re.compile(r"([초중고][1-6]) (수학|영어)")
SUMMARY = re.compile(r'(<p\b[^>]*data-answer-summary="[^"]+"[^>]*>)([^<>]+)(</p>)')
LEAD = re.compile(r"(.+?) 안내에 연결된 지점은 (.+?)이며, 주소는 (.+?)입니다\. (.+)")
REGISTER = re.compile(r'<span class="tag">등록 학원명</span><h3>([^<>]+)</h3><p>([^<>]+)</p>')
VISIT = re.compile(r'<span class="tag">안내 센터</span><h3>([^<>]+)</h3><p>([^<>]+)</p>')
ADVICE = re.compile(r'(<h2 id="advice-heading"[^>]*>)[^<]+(</h2>\s*<p itemprop="text"[^>]*>)[^<]+(</p>)')
LD = re.compile(r'(<script\b[^>]*type="application/ld\+json"[^>]*>)(.*?)(</script>)', re.S)
CARD = re.compile(r'<article class="find-card"[^>]*>.*?</article>', re.S)
GRADES = re.compile(r'(<h3>(수학|영어) 가능 학년</h3><p>)([초중고1-6, ]+)(</p>)')
NOTICE = '<p>현재 반 편성과 시간표는 상담에서 확인</p>'
HOME = (
    ("식사동", "고양", DIRECTORY, "과목별 학년"),
    ("약사동", "울산", "/과목별학원/고등수학학원/", "고등 수학"),
    ("상무지구", "광주", "/전국학원/중등영어학원/", "중등 영어"),
    ("덕풍동", "하남", DIRECTORY, "과목별 학년"),
)


def once(pattern, raw, edit):
    text, count = pattern.subn(edit, raw)
    if count != 1:
        raise ValueError(f"Expected one {pattern.pattern[:45]}, got {count}")
    return text


def link(path, label, aria=None):
    context = f' aria-label="{escape(aria)}"' if aria else ""
    spacing = "padding:5px 0" if aria else "padding:10px 0;min-height:44px;font-weight:700"
    return f'<a href="{escape(path)}"{context} style="{INK};{spacing}">{escape(label)}</a>'


def file_at(root, path):
    if not path.startswith("/") or not path.endswith("/") or ".." in path.split("/"):
        raise ValueError(path)
    return root / path.lstrip("/") / "index.html"


def verified_lots(root, records):
    # Never derive a lot number from neighboring areas. Require the exact pair
    # already published on this center's own profile and an unambiguous record.
    locations = data("branch-locations.json")
    profiles = {}
    for rec in records.values():
        path = rec["hub"]
        row = locations.get(path, {})
        road, lot = row.get("road"), row.get("lot")
        if (not road or not lot or row.get("note") or not row.get("source")
                or rec["name"] != "와와학습코칭센터 " + row["name"]
                or not re.search(re.escape(road) + r"(?![\d-])", rec["address"])):
            continue
        if path not in profiles:
            profiles[path] = file_at(root, path).read_bytes().decode()
        if road + " · " + lot in unescape(profiles[path]):
            rec["lot"] = lot


def homepage(raw, records, info):
    buttons = []
    for key, city, base, label in HOME:
        display, branch, _ = info["areas"][key]
        target = base + key + "/"
        if info["routes"][target][0] != key or city not in records[key]["address"]:
            raise ValueError(key)
        buttons.append(f'<a class="btn btn-ghost" href="{target}">{city} {display} · {branch} {label}</a>')
    block = (
        '<div data-local-start="districts" style="margin:18px 0 0;word-break:keep-all">'
        '<h2 style="margin:0 0 10px;font-size:1.13rem">동네에서 안내하는 지점과 과목 살펴보기</h2>'
        '<div style="display:flex;flex-wrap:wrap;gap:8px">' + "".join(buttons) + "</div></div>"
    )
    pos = raw.index("</nav>", raw.index('aria-label="지역별 동네와 센터 찾기"'))
    return raw[:pos] + block + raw[pos:]


def directory(raw, records, stats):
    visited = set()

    def edit(m):
        card = m[0]
        ref = re.search(r'<a class="find-link" href="([^"]+)"', card)
        if not ref:
            raise ValueError("Missing area card")
        path = unquote(ref[1])
        key = path.rstrip("/").split("/")[-1]
        if path != DIRECTORY + key + "/" or key in visited:
            raise ValueError(path)
        visited.add(key)
        rec = records[key]
        # The text and the ID must both identify this branch. Do not guess a
        # teacher profile, a legal name or a second address from the area name.
        original = '<p class="find-center">' + escape(rec["name"]) + '</p>'
        if original not in card or escape(rec["address"]) not in card:
            return card
        if rec["hub"]:
            action = link(rec["hub"], "선생님 소개", rec["name"] + " 선생님 소개")
            card = card.replace(original, original[:-4] + " · " + action + "</p>", 1)
            stats["directory profiles"] += 1
        name = rec["legal"]
        if name and 'data-search="' in card and escape(name) not in card:
            card = card.replace('data-search="', 'data-search="' + escape(name) + ' ', 1)
            card = card.replace('<p class="find-address">', '<p>등록명 · ' + escape(name) +
                                '</p><p class="find-address">', 1)
            stats["searchable names"] += 1
        return card

    raw = CARD.sub(edit, raw)
    if visited != set(records):
        raise ValueError("Directory coverage changed")
    return raw.replace("동네·센터·학교로 찾기", "동네·지점·등록 학원명·학교로 찾기", 1)


def grade_menu(raw, key, rec, routes, stats):
    """Link only the grades displayed on the local card and its matching detail."""
    start = raw.index('id="center-information"')
    end = raw.index("</section>", start)
    section = raw[start:end]
    linked = []

    def expand(m):
        subject = m[2]
        items = []
        for grade in m[3].split(", "):
            path = f"/과목별학원/{grade}{subject}학원/{key}/"
            if path in routes and grade in rec["grades"].get(subject, ()):
                label = escape(rec["town"] + " " + grade + " " + subject + " 학습 예시")
                items.append(f'<a href="{path}" aria-label="{label}" data-local-grade="{grade}" '
                             'style="box-sizing:border-box;display:inline-block;margin:2px 0;min-width:44px;'
                             'border:1px solid #d7cdb6;background:#fffdf8;border-radius:7px;line-height:42px;'
                             'font-size:15px;text-align:center;font-weight:700;color:#654711;text-decoration:underline;'
                             f'text-underline-offset:3px">{grade}</a>')
                linked.append(path)
            else:
                items.append(escape(grade))
        return m[1] + " ".join(items) + m[4]

    section = GRADES.sub(expand, section)
    if linked:
        first = '<div class="card-grid">'
        intro = ('<p data-grade-menu="local" style="margin:10px 0 15px;line-height:1.65;word-break:keep-all">'
                 '수학·영어에서 밑줄 친 학년을 누르면 학교 진도에 맞춰 집에서 풀어볼 예시와 상담 질문을 볼 수 있습니다.</p>')
        section = section.replace(first, intro + first, 1)
        stats["grade links"] += len(linked)
    if '현재 반 편성·시간표·정원은 상담' in section:
        stats["repeated notes"] += section.count(NOTICE)
        section = section.replace(NOTICE, "")
    return raw[:start] + section + raw[end:]


def schema(raw, old=None, revised=None):
    # Keep the publishing date, IDs, business data, images and FAQ answers.
    # Only touch the page/article which describes this document.
    def sync(m):
        obj = json.loads(m[2])
        changed = False
        for node in obj.get("@graph", [obj]):
            if node.get("@type") not in ("WebPage", "Article"):
                continue
            if old and node.get("abstract") == old:
                node["abstract"] = revised
                changed = True
            if "dateModified" in node and node["dateModified"] < DAY:
                node["dateModified"] = DAY
                changed = True
        if not changed:
            return m[0]
        content = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
        return m[1] + content + m[3]
    return LD.sub(sync, raw)


def record(raw, info, key, paths):
    town, branch, profile = info["areas"][key]
    block = raw.split('id="center-information"', 1)[1].split("</section>", 1)[0]
    center = VISIT.search(block)
    if not center:
        raise ValueError("Missing original address " + key)
    name, address = map(unescape, center.groups())
    if profile and (profile not in paths or branch not in name):
        profile = ""
    registration = REGISTER.search(block)
    legal = unescape(registration[1]) if registration and "등록" in registration[2] else ""
    grades = {m[2]: m[3].split(", ") for m in GRADES.finditer(block)}
    return dict(town=town, name=name, address=address, hub=profile, legal=legal, grades=grades,
                school='id="school-information"' in raw)


# Distinct questions for parents taking a real school document to a consultation.
MATERIALS = {
    ("초", "수학"): "교과서에서 그림으로 설명할 수 있는 문제와 식으로만 푼 문제를 하나씩 골라 보세요.",
    ("초", "영어"): "학교에서 배운 표현을 듣고 이해하는지, 자기 상황에 맞게 말할 수 있는지 따로 표시하세요.",
    ("중", "수학"): "수행평가 안내문에 풀이 과정 배점이 있다면 학교 답안에서 설명을 생략한 줄을 찾아보세요.",
    ("중", "영어"): "학교 프린트에서 서술형에 써야 하는 표현과 문장을 바꿔 써도 되는 부분을 구분하세요.",
    ("고", "수학"): "시간표의 수학 과목명과 시험 범위표의 단원명을 짝지어 적고, 질문할 문제에 표시하세요.",
    ("고", "영어"): "교과서와 추가 지문 중 시험에 포함되는 부분을 가르고, 정답의 근거가 불분명한 문장을 표시하세요.",
}
PREFACE = ("아래는 가정에서 활용하는 일반 학습 점검 예시입니다. 현재 학교·교재에서 배우는 내용에 해당할 때 활용하고, "
           "아직 배우지 않은 내용은 현재 진도에 맞춰 확인해 주세요. 학생의 학습 수준과 센터의 실제 수업 구성은 상담에서 확인할 수 있습니다.")


RECORD_CARD = re.compile(
    r'(<article class="info-card" id="section-04"><h3>)오답을 질문으로 기록하기(</h3><p>)[^<]+'
    r'(</p><p>)교재 이름·쪽수와 혼자 해결한 부분을 함께 표시하면 상담에서 현재 학습 상태를 설명하기 쉽습니다\.(</p>)'
)
QUESTION_CARD = re.compile(
    r'(<article class="info-card" id="section-06"><h3>)상담에서 확인할 질문(</h3><p>)[^<]+(</p>)'
)


def lesson(raw, topic, stats):
    record, check, question = NOTEBOOK[topic]
    raw, n = RECORD_CARD.subn(
        lambda m: m[1] + topic + " 복습 기록" + m[2] + escape(record) + m[3] + escape(check) + m[4], raw)
    stats["notebooks"] += n
    raw, n = QUESTION_CARD.subn(
        lambda m: m[1] + topic + " 상담 질문 예시" + m[2] + escape(question) + m[3], raw)
    stats["lesson questions"] += n
    return raw


def local_detail(raw, path, key, topic, rec, info, stats):
    # Avoid new claims about courses, location or enrollment. Keep the actual
    # address, registered name, availability status and contact information.
    grade = GRADE.fullmatch(topic)
    if grade:
        raw = lesson(raw, topic, stats)
    question, solution = EXAMPLES[topic]
    example = "집에서 해 볼 예시" if grade else "상담 전 점검"
    raw = once(ADVICE, raw, lambda m: m[1] + escape(question) + m[2] +
               f'<strong>{example}</strong> ' + escape(solution) + m[3])
    stats["topic questions"] += 1
    old = new = None
    center = VISIT.search(raw)
    if not center or not SUMMARY.search(raw):
        raise ValueError(path)
    actual, addr = map(unescape, center.groups())
    same = (actual, addr) == (rec["name"], rec["address"])
    area = DIRECTORY + key + "/"
    if not topic:
        if area != path:
            raise ValueError(path)
        raw = grade_menu(raw, key, rec, info["routes"], stats)
    elif grade and same:
        level, subject = grade.groups()
        if rec["school"] and PREFACE in raw:
            note = MATERIALS[level[0], subject]
            action = link(area + "#school-information", rec["town"] + " 학교급별 자료 준비 방법")
            raw = raw.replace(PREFACE, "현재 진도에 맞는 가정 학습 예시를 골라 보세요. " + note + "<br>" + action, 1)
            stats["school links"] += 1
    elif topic == "고등 수학" and same and rec["legal"]:
        original = ("동네 안내 수는 센터 수와 다릅니다. 실제 방문지는 위의 센터 정보에 적힌 주소를 확인하고, "
                    "출발할 곳과 희망 방문 시각을 알려 주세요.")
        if original in raw and rec["legal"] in unescape(raw):
            action = link(area + "#center-information", rec["town"] + " 과목별 학년표")
            raw = raw.replace(original, "학원 등록 정보를 대조할 때는 ‘" + escape(rec["legal"]) +
                              "’과 위 주소를 함께 확인하세요. " + action, 1)
            stats["registration links"] += 1

    if grade and '현재 수업 시간·반 편성·정원은 상담에서 확인해 주세요.' in raw:
        stats["repeated notes"] += raw.count(NOTICE)
        raw = raw.replace(NOTICE, "")

    if same and rec.get("lot") and rec["lot"] not in raw:
        tag = '<p data-visit-lot="confirmed" style="margin-top:5px;line-height:1.6">지번 · ' + escape(rec["lot"]) + '</p>'
        # Grade links can change the offset. Insert against the actual card.
        marker = center[0]
        if raw.count(marker) != 1:
            raise ValueError("Address changed on " + path)
        raw = raw.replace(marker, marker + tag, 1)
        stats["lot numbers"] += 1

    m = SUMMARY.search(raw)
    parts = LEAD.fullmatch(unescape(m[2]))
    if parts and parts[2] == actual and parts[3] == addr:
        old = unescape(m[2])
        tail = parts[4]
        listed = re.fullmatch(r"제공 자료에 ([초중고1-6·]+) (영어|수학) 가능 학년이 기재돼 있습니다\. 현재 시간표·모집 여부는 지점에 확인해 주세요\.", tail)
        if listed:
            particle = "이" if listed[2] == "수학" else "가"
            tail = f"지점 학년표에 {listed[1]} {listed[2]}{particle} 기재돼 있습니다. 시간표와 모집 여부는 지점에 확인해 주세요."
        elif not topic:
            tail = "과목별 안내 학년을 비교하고 현재 반 편성과 수업 시간은 지점에 확인해 주세요."
        # Preserve the exact wording for unconfirmed grades.
        new = f"{parts[1]} 상담 지점은 {actual}입니다. 방문 주소는 {addr}입니다. {tail}"
        raw = raw[:m.start(2)] + escape(new, quote=False) + raw[m.end(2):]
        stats["summaries"] += 1
    return schema(raw, old, new)


def icon(root):
    # Store the existing PNG verbatim in a one-image ICO container.
    picture = (root / "assets/site-favicon.png").read_bytes()
    if (picture[:8] != b"\x89PNG\r\n\x1a\n" or picture[12:16] != b"IHDR" or
            struct.unpack(">IIBB", picture[16:26]) != (96, 96, 8, 6)):
        raise ValueError("Check favicon dimensions and format")
    ico = struct.pack("<HHHBBBBHHII", 0, 1, 1, 96, 96, 0, 0, 1, 32, len(picture), 22) + picture
    dest = root / "favicon.ico"
    if dest.exists() and dest.read_bytes() != ico:
        raise ValueError("A different favicon already exists")
    dest.write_bytes(ico)


def publish(root, host):
    if host != "xn--2z1b50xixca111l.com":
        raise ValueError(host)
    info = data("inquiry-topics.json")
    sm = root / "sitemap.xml"
    xml = sm.read_bytes().decode("utf-8")
    urls = [e.text for e in ET.fromstring(xml).findall("{*}url/{*}loc")]
    paths = {unquote(urlsplit(u).path) for u in urls}
    changes = set(info["routes"]) | {DIRECTORY, "/"}
    if not changes <= paths or len(paths) != len(urls):
        raise ValueError("Missing or duplicate URL")
    records = {k: record(file_at(root, DIRECTORY + k + "/").read_bytes().decode(), info, k, paths)
               for k in info["areas"]}
    verified_lots(root, records)
    stats = Counter()
    for path in sorted(changes):
        file = file_at(root, path)
        raw = file.read_bytes().decode()
        if path == "/":
            out = schema(homepage(raw, records, info))
        elif path == DIRECTORY:
            out = schema(directory(raw, records, stats))
        else:
            key, idx = info["routes"][path]
            topic = info["topics"][idx][4]
            out = local_detail(raw, path, key, topic, records[key], info, stats)
        if 'data-visit-lot=' in out and out.find('<p data-visit-lot=') != VISIT.search(out).end():
            raise ValueError("Lot outside address card " + path)
        if out == raw or len(out.encode()) > 25 * 1024 ** 2:
            raise ValueError(path)
        file.write_bytes(out.encode())
    if not all(stats[k] for k in ("grade links", "directory profiles", "school links", "summaries",
                                    "notebooks", "lesson questions", "lot numbers")):
        raise ValueError(stats)
    revised = dates(xml, changes, DAY)
    if urls != [e.text for e in ET.fromstring(revised).findall("{*}url/{*}loc")]:
        raise ValueError("Public URL change")
    sm.write_bytes(revised.encode())
    icon(root)
    print("Reviewed", len(paths), "updated", len(changes), dict(stats))
