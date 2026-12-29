"""Final pass over the public catalogue. No raw input sheets or live lookups at build time."""
from collections import Counter
from hashlib import sha256
from html import escape, unescape
import json
from pathlib import Path
import re
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree as ET

from neighborhood import LD, VISIT, SUMMARY, REGISTER, GRADE, file_at, data, dates
from visit_tasks import PRACTICE

HERE = Path(__file__).parent
PLAN = data("visit-guide.json")
INFO = data("inquiry-topics.json")
LOCATIONS = data("branch-locations.json")
CORRECTIONS = {v["street"]: v["unit"] for v in PLAN["units"].values()}
UNIT = re.compile("(?:" + "|".join(map(re.escape, CORRECTIONS)) + r")(?![0-9층호-])")
SKIP = re.compile(r'<(?:script|style)\b[^>]*>.*?</(?:script|style)>|<[^>]*>', re.S | re.I)
CARDS = re.compile(r'(<article class="info-card" id="section-0([123])">)(.*?)(</article>)', re.S)
SCHOOL = re.compile(r'(?:<section[^>]+id="school-information".*?</section>|<article[^>]+id="section-05".*?</article>)', re.S)
STUDY_HEADING = re.compile(r'(<section[^>]*id="study-guide"[^>]*>.*?<h2>)([^<]+)(</h2>)', re.S)
MAP_INTRO = re.compile(r'<p class="lead">[^<]{0,130}(?:방문 전 실제 이동 동선과 상담 가능 시간을 함께 확인해 주세요\.|실제 방문·상담 전에는 주소와 이동 동선을 함께 확인해 주세요\.)</p>')
PARENT = re.compile(r'<p class="lead">[^<]{0,60}상담에서는 최근에 배운 자료 한 가지를 골라 학생의 풀이·읽기 흔적을 보여 주세요\. 아래는 상담 질문을 준비하는 예시이며, 지점의 실제 수업 구성이나 학생 사례를 뜻하지 않습니다\.</p>')
OUTCOME = ("보호자는 학교·통학 일정과 공부할 수 있는 시간을 함께 적어 오세요. 상담 후에는 먼저 보완할 내용 한 가지, "
           "학생이 혼자 다시 해볼 과제, 다음 확인 시점을 기록하면 제안받은 계획을 비교하기 좋습니다.")
PRESERVE = re.compile(
    r'<(?:img|picture|source|iframe|video|figure|a|form|button|input|textarea|map)\b[^>]*>'
    r'|</?(?:header|main|section|nav|aside|article|details|footer)\b[^>]*>'
    r'|<link\b[^>]*rel="canonical"[^>]*>', re.I)
PLAN_TEXT = {
    "visit": ("교재를 펴고 설명 없이도 풀리는 부분과 질문이 필요한 부분을 각각 표시하세요.",
              "상담이 끝나면 학생이 이해한 설명을 한 문장으로 적고, 혼자 다시 확인할 날짜를 정하세요."),
    "check": ("처음 쓴 답과 고친 답을 함께 보여 주세요. 바꾼 이유를 말하기 어려운 곳이 첫 질문입니다.",
              "다음에는 정답을 가리고 같은 실수를 알아챌 수 있는지 확인하세요. 힌트가 필요했다면 어떤 말이 도움이 됐는지 기록해 두세요."),
    "transfer": ("전에 풀어 본 문제와 조건이 다른 문제를 짝지어, 두 번째 문제에서 달라진 부분을 표시하세요.",
                 "조건을 한 번 더 바꿔도 같은 방법이 통하는지 확인하고, 통하지 않는 경우를 다음 질문으로 적으세요."),
    "talk": ("학생은 어려웠던 대목을 가리키고 보호자는 답을 알려 주기 전에 그 이유를 물어보세요.",
             "학생의 설명 중 근거가 빠진 곳 한 군데만 골라 다음 날 역할을 바꿔 설명해 보세요."),
    "plan": ("일주일 기록에서 혼자 끝낸 공부와 도움을 받아 마친 공부를 나눠 보세요.",
             "귀가 후 실제로 남는 시간 안에서 한 번에 끝낼 복습량을 정하고 첫 주의 실행 여부를 점검하세요."),
}


def fix_units(value):
    return UNIT.sub(lambda m: m[0] + CORRECTIONS[m[0]], value)


def correct_text(raw):
    # Work on visible text only. The route, map URL, alt text, form values,
    # stylesheet and tracking code are deliberately left byte-for-byte intact.
    if not UNIT.search(raw):
        return raw
    parts = []
    last = 0
    for tag in SKIP.finditer(raw):
        parts.extend((fix_units(raw[last:tag.start()]), tag[0]))
        last = tag.end()
    return "".join(parts) + fix_units(raw[last:])


def repair_schema(raw, old, new, legal, area, date):
    def visit(m):
        doc = json.loads(m[2])
        nodes = doc.get("@graph", [doc])
        edited = False
        services = [item.get("areaServed") for item in nodes if item.get("@type") == "Service"]
        for n in nodes:
            kind = n.get("@type")
            addr = n.get("address")
            if isinstance(addr, dict) and isinstance(addr.get("streetAddress"), str):
                street = addr["streetAddress"]
                if fix_units(street) != street:
                    addr["streetAddress"] = fix_units(street)
                    edited = True
                if area and area[0] == n.get("name") and area[1] == addr["streetAddress"]:
                    # A single organization ID is shared by several neighborhoods.
                    # Keep locality coverage on the relevant Service only.
                    if n.get("areaServed") and n["areaServed"] in services:
                        del n["areaServed"]
                        edited = True
                    if legal and not n.get("legalName"):
                        n["legalName"] = legal
                        edited = True
            if kind in ("WebPage", "Article", "CollectionPage", "ProfilePage"):
                if date and "dateModified" in n and n["dateModified"] < PLAN["date"]:
                    n["dateModified"] = PLAN["date"]
                    edited = True
                if old and n.get("abstract") and kind in ("WebPage", "Article"):
                    # Source text may already have the verified floor or suite
                    # while the original JSON still uses the uncorrected address.
                    n["abstract"] = new
                    edited = True
            if area and area[2] == "창곡동" and area[3] == "위례점":
                if isinstance(n.get("areaServed"), dict) and n["areaServed"].get("name") == "서울 송파구 창곡동":
                    n["areaServed"]["name"] = "경기 성남시 수정구 창곡동"
                    edited = True
                mentions = n.get("mentions", [])
                if isinstance(mentions, list):
                    for e in mentions:
                        if isinstance(e, dict) and e.get("@type") == "Thing" and e.get("name") in ("서울", "송파구"):
                            e["name"] = {"서울": "경기", "송파구": "성남시 수정구"}[e["name"]]
                            edited = True
        if not edited and not UNIT.search(m[2]):
            return m[0]
        body = json.dumps(doc, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
        return m[1] + fix_units(body) + m[3]
    return LD.sub(visit, raw)


def task_cards(topic, purpose):
    title, problem, answer, second, proof, ask = PRACTICE[topic]
    if purpose == "check":
        return (("어디서 잘못됐을까요?", problem, answer),
                ("한 번 더 풀어 보기", second, proof),
                ("답을 가리고 설명하기", ask, "처음 생각과 달라진 부분을 표시하고, 고친 이유를 공책에 한 줄로 남겨 보세요."))
    if purpose == "transfer":
        return (("먼저 혼자 해 보기", second, proof),
                ("기본 문제와 비교하기", problem, answer),
                ("달라진 조건 찾기", ask, "두 문제에서 공통으로 쓸 수 있었던 방법과 새로 살펴야 했던 단서를 각각 적으세요."))
    if purpose == "talk":
        return (("학생이 먼저 설명하기", problem, "설명을 들은 다음에만 이 답과 비교하세요. " + answer),
                ("보호자가 물어보기", ask, "정답을 말해 주기 전에 학생이 어떤 부분을 근거로 삼았는지 들어 보세요."),
                ("역할을 바꿔 확인하기", second, proof))
    return (("오늘 풀 문제", problem, answer), ("다음 날 확인할 문제", second, proof),
            ("주말에 되짚을 질문", ask, "교재를 다시 찾아본 곳을 표시하고, 남은 질문 하나를 다음 공부 전에 읽어 보세요."))


def study(raw, topic, purpose, school, stats):
    title = PRACTICE[topic][0]
    if purpose != "visit":
        tasks = task_cards(topic, purpose)

        def card(m):
            if re.search(r"<(?:a|img|iframe|button|input|figure|picture)\b|\bid=", m[3]):
                raise ValueError("Check exercise markup")
            heading, question, solution = tasks[int(m[2]) - 1]
            return (m[1] + "<h3>" + escape(heading) + "</h3><p>" + escape(question) +
                    "</p><p><strong>확인 방법</strong> " + escape(solution) + "</p>" + m[4])
        if len(CARDS.findall(raw)) == 3:
            raw = CARDS.sub(card, raw)
            head = topic + " · " + title + " 연습"
            raw = STUDY_HEADING.sub(lambda m: m[1] + head + m[3], raw, count=1)
            stats["worked tasks"] += 1
    intro, follow = PLAN_TEXT[purpose]
    intro = (school + " 학생이라면 최근 과제 한 장을 골라 보세요. " if school else "") + intro
    raw = PARENT.sub(lambda _: '<p class="lead">' + escape(intro) +
                     " 아래 내용은 상담 준비 예시이며 실제 수업이나 학생 사례를 뜻하지 않습니다.</p>", raw, count=1)
    raw = raw.replace(OUTCOME, follow, 1)
    return raw


def record_question(topic, purpose, school):
    subject = topic.split()[-1] if topic else ""
    item = {"수학": "답안에서 처음 세운 식", "영어": "교과서에서 읽은 문장",
            "": "최근 과제에서 혼자 해결한 부분"}[subject]
    action = {
        "visit": "어떤 근거로 그렇게 생각했는지 학생이 먼저 설명해 보세요.",
        "check": "채점 전과 후에 달라진 대목을 색으로 구분해 보세요.",
        "transfer": "같은 단원에서 조건이 달라진 문제를 하나 더 찾아보세요.",
        "talk": "보호자가 보충 설명 없이도 이해할 수 있는지 말로 확인하세요.",
        "plan": "날짜별로 모아 두고 설명이 어려웠던 날의 과제를 다시 펴 보세요.",
    }[purpose]
    start = school + " 학생이라면 " if school else ""
    return start + item + "에 표시하고 " + action

def visit_passage(raw, key, topic, stats):
    town, branch, profile = INFO["areas"][key]
    area = PLAN["areas"][key]
    purpose = area["focus"]
    if area["branch"] != branch:
        raise ValueError("Check branch " + key)
    stats[purpose] += 1
    visit = VISIT.search(raw)
    name, full = map(unescape, visit.groups())
    if branch not in name:
        raise ValueError((key, name, branch))
    legal = REGISTER.search(raw)
    legal = unescape(legal[1]) if legal and "등록" in legal[2] else ""
    loc = LOCATIONS.get(profile, {})
    lot = loc.get("lot", "").split(" ")[0]
    if not (loc.get("name") == branch and loc.get("road") and loc["road"] in full
            and not loc.get("note") and loc.get("lot") and loc["lot"] in unescape(raw)
            and re.fullmatch(r"[가-힣0-9]+(?:동|리|읍|가|면)", lot)):
        lot = ""
    if branch == "위례점" and key in ("창곡동", "위례", "위례신도시") and "위례광장로 300" in full:
        if key == "창곡동":
            raw = raw.replace("<span>서울</span><span>송파구</span>", "<span>경기</span><span>성남시 수정구</span>")
        else:
            raw = raw.replace("<span>서울</span><span>송파구</span>", "<span>위례 생활권</span><span>방문지 · 성남시 수정구</span>")
    if branch == "위례점" and key in ("위례", "위례신도시") and lot == "창곡동":
        raw = raw.replace("와와학습코칭센터 위례점 선생님 소개</a> · 경기 성남시 수정구 위례광장로 300 · ",
                          "성남시 창곡동 위례점</a> · ", 1)
    # The previous hero repeated the same road address directly above the lead.
    if lot and loc["lot"] in raw:
        lead_link = re.search(r'(<div data-place-guide="visit"[^>]*><a data-place-link="location"[^>]*>)([^<]+)(</a> · )([^<]+)(</div>)', raw)
        if (lead_link and loc["road"] in unescape(lead_link[4]) and branch in lead_link[2]
                and loc["road"] in unescape(SUMMARY.search(raw)[2])):
            label = escape(branch) + " 지점 정보"
            revised = lead_link[1] + label + lead_link[3] + "지번 " + escape(loc["lot"]) + lead_link[5]
            raw = raw[:lead_link.start()] + revised + raw[lead_link.end():]
            stats["short location"] += 1
    prior = SUMMARY.search(raw)
    old = unescape(prior[2])
    match = re.fullmatch(r"(.+?) 상담 지점은 " + re.escape(name) + r"입니다\. 방문 주소는 " +
                         re.escape(full) + r"입니다\. (.+)", old)
    new = old
    if match:
        first, tail = match.groups()
        if lot and lot != town:
            lead = f"{first} 상담 지점은 {lot}에 있는 {name}입니다."
        elif lot:
            lead = f"{first} 상담 지점인 {name}의 주소는 {full}입니다."
        else:
            lead = f"{first} 상담 지점은 {name}입니다."
        if not lot or lot != town:
            lead += f" 방문 주소는 {full}입니다."
        if "수강 가능 여부가 확인되지 않습니다" in tail:
            lead = f"{name}의 주소는 {full}입니다."
            new = f"{town}에서 {topic} 수업을 찾으시나요? {tail} {lead}"
        else:
            new = lead + " " + tail
        raw = raw[:prior.start(2)] + escape(new, quote=False) + raw[prior.end(2):]
        stats["plain summaries"] += 1

    elif old.endswith("선생님 소개에서 그 부분을 지도하는 방법을 비교해 보세요."):
        # Retain the five individually written study prompts and place their
        # verified contact location before the prompt.
        new = f"{town} {topic} 상담 지점은 {name}입니다. 방문 주소는 {full}입니다. {old}"
        raw = raw[:prior.start(2)] + escape(new, quote=False) + raw[prior.end(2):]
        stats["specific summaries"] += 1

    sec = SCHOOL.search(raw)
    shown = unescape(sec[0]) if sec else ""
    level = "초중고".find(topic[0]) if topic else -1
    options = area["schools"][level] if level >= 0 else []
    school = next((s for s in options if re.search(r"(?<![가-힣])" + re.escape(s) + r"(?!학교)", shown)), "")
    if school:
        stats["matching school"] += 1
    if GRADE.fullmatch(topic):
        raw = study(raw, topic, purpose, school, stats)
    elif sec and sec[0].endswith("</section>"):
        action = record_question(topic, purpose, school)
        if not topic:
            action = {
                "visit": "현재 학년과 학교 진도에 맞춰 최근 과제 중 설명을 듣고 싶은 한 장을 골라 보세요.",
                "check": "어느 과목부터 물어볼지 고민된다면 최근 과제별로 시작 시간과 멈춘 곳을 적어 보세요. 혼자 다시 시작하기 어려웠던 과목부터 질문하세요.",
                "transfer": "지난주에 설명을 들은 과제와 이번 주에 혼자 해 본 과제를 비교하세요. 비슷한 내용인데도 막혔다면 달라진 조건을 짚어 보세요.",
                "talk": "학생과 보호자가 각각 다음 상담에서 물어볼 과목을 적고, 서로 다른 과목을 골랐다면 이유를 이야기해 보세요.",
                "plan": "일주일 중 과제가 가장 많이 겹치는 날을 골라 과목별 마감과 이동 시간을 먼저 정리하세요.",
            }[purpose]
        raw = raw[:sec.end()-10] + '<p data-study-material="local">' + escape(action) + "</p>" + raw[sec.end()-10:]
        stats["area preparation"] += 1

    # Keep map and all media in their own sections. Only edit the preceding text.
    destination = f"{lot} {branch}" if lot and lot != town else branch
    route = {
        "visit": f"지도에서 {destination} 위치를 확인하세요. 첫 방문이라면 도착 후 어디에서 만날지 미리 정해 두세요.",
        "check": f"{town}에서 출발한다면 지도에서 {destination} 위치를 먼저 확인하세요. 하교 후 출발할 수 있는 시각을 기준으로 상담 일정을 조율하세요.",
        "transfer": f"{town}에서 {destination}까지 학교에서 바로 갈 때와 집을 거칠 때의 도착 시각을 비교해 보세요. 방문 날짜에 맞는 경로를 확인하세요.",
        "talk": f"학생과 함께 {destination}까지의 길을 살펴보고, 수업 후 보호자와 만날 장소와 귀가 방법을 정해 두세요.",
        "plan": f"{town}에서 {destination}까지 이동하는 날은 귀가에 걸리는 시간도 넣어서 저녁 일정을 짜 보세요.",
    }[purpose]
    raw, n = MAP_INTRO.subn(lambda _: '<p class="lead">' + escape(route) + "</p>", raw, count=1)
    stats["visit notes"] += n
    return repair_schema(raw, old, new, legal, (name, full, key, branch), True)


def static_assets(root):
    result = []
    for ext in ("css", "js"):
        blob = (HERE / ("visit-menu." + ext)).read_bytes().replace(b"\r\n", b"\n")
        name = "assets/visit-menu-" + sha256(blob).hexdigest()[:12] + "." + ext
        (root / name).write_bytes(blob)
        result.append("/" + name)
    return '<link rel="stylesheet" href="' + result[0] + '"><script defer src="' + result[1] + '"></script>'


def transform(raw, path, assets, stats):
    fixed = correct_text(raw)
    if fixed != raw:
        stats["address pages"] += 1
    if path in INFO["routes"]:
        key, i = INFO["routes"][path]
        fixed = visit_passage(fixed, key, INFO["topics"][i][4], stats)
    elif fixed != raw or UNIT.search(raw):
        fixed = repair_schema(fixed, None, None, None, None, True)
    body_change = fixed != raw
    if '<header class="nav-wrap">' in fixed and "nav-links" in fixed:
        if fixed.count("</head>") != 1 or "/assets/visit-menu-" in fixed:
            raise ValueError(path)
        fixed = fixed.replace("</head>", assets + "</head>", 1)
        stats["menu"] += 1
    return fixed, body_change


def publish(root, host):
    if host != "xn--2z1b50xixca111l.com":
        raise ValueError(host)
    xml = root / "sitemap.xml"
    text = xml.read_bytes().decode("utf-8")
    paths = [unquote(urlsplit(u.text).path) for u in ET.fromstring(text).findall("{*}url/{*}loc")]
    if not set(INFO["routes"]).issubset(paths) or set(PLAN["areas"]) != set(INFO["areas"]):
        raise ValueError("Recheck catalogue")
    stats = Counter()
    assets = static_assets(root)
    updated = set()
    for path in paths:
        page = file_at(root, path)
        src = page.read_bytes().decode()
        out, changed = transform(src, path, assets, stats)
        if PRESERVE.findall(src) != PRESERVE.findall(out):
            raise ValueError("Media, map, link or section change on " + path)
        if path in INFO["routes"]:
            if not VISIT.search(out) or not SUMMARY.search(out):
                raise ValueError("Missing center summary on " + path)
            if (VISIT.search(out)[1] != VISIT.search(src)[1] or
                    VISIT.search(out)[2] != fix_units(VISIT.search(src)[2])):
                raise ValueError("Unexpected visit address on " + path)
            summary = unescape(SUMMARY.search(out)[2])
            for match in LD.finditer(out):
                obj = json.loads(match[2])
                for node in obj.get("@graph", [obj]):
                    if node.get("@type") in ("WebPage", "Article") and node.get("abstract"):
                        if node["abstract"] != summary:
                            raise ValueError("Page and structured summary disagree on " + path)
        if changed:
            updated.add(path)
        if out != src:
            page.write_bytes(out.encode())
    if not stats["worked tasks"] or not stats["address pages"] or not stats["menu"]:
        raise ValueError(stats)
    xml.write_bytes(dates(text, updated, PLAN["date"]).encode())
    print("Visit review", len(paths), len(updated), dict(stats))
