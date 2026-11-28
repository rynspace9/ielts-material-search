#!/usr/bin/env python3
"""Local, source-linked Cambridge 16 Test 1 pilot search."""
import argparse
from contextlib import closing
import hashlib
import html
import re
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

import libraries

ROOT = Path(__file__).resolve().parent
DEFAULT_PDF = Path("/Users/liuyao/雅思真题/雅思真题pdf/Cambridge-IELTS-16.pdf")
DEFAULT_OCR = Path("/Users/liuyao/雅思真题/雅思真题pdf/Cambridge-IELTS-16.ocr.txt")
DEFAULT_DB = ROOT / "data" / "pilot.sqlite"

# Boundaries were checked against Test 1 page images, not the held-out Test 2.
GROUPS = [
    (1, "判断题", 1, 7, 20, "Questions 1-7", None),
    (1, "表格填空", 8, 13, 21, "Questions 8-13", None),
    (2, "标题匹配", 14, 20, 22, "Questions 14-20", None),
    (2, "笔记填空", 21, 24, 25, "Questions 21-24", "Questions 25-26"),
    (2, "多选题", 25, 26, 25, "Questions 25-26", None),
    (3, "单选题", 27, 30, 28, "Questions 27-30", None),
    (3, "摘要选词填空", 31, 34, 29, "Questions 31-34", None),
    (3, "人物匹配", 35, 40, 30, "Questions 35-40", None),
]
TITLES = {1: "Why we need to protect polar bears",
          2: "The Step Pyramid of Djoser", 3: "The future of work"}
ALIASES = {
    "判断题": ("判断题", "判断", "true false not given", "tfng"),
    "表格填空": ("表格填空", "表格题"),
    "标题匹配": ("标题匹配", "heading matching", "headings"),
    "笔记填空": ("笔记填空", "notes completion"),
    "多选题": ("多选题", "多选"),
    "单选题": ("单选题", "单选"),
    "摘要选词填空": ("摘要选词填空", "摘要填空", "summary completion"),
    "人物匹配": ("人物观点匹配", "人物匹配", "人名匹配"),
}
UNSUPPORTED = ("保留态度", "让步", "因果", "双重否定", "double negative", "类似", "表达作用", "跨页")

# These are recall cues, not guarantees of the relation in context.
LOGIC = {
    "对比": {
        "aliases": ("对比", "比较", "差异", "comparison", "comparision", "compare",
                    "difference", "contrast", "unlike", "whereas"),
        "pattern": r"\b(?:compar(?:e|es|ed|ing|ison|isons|ative|atively)|"
                   r"differ(?:s|ed|ing|ent|ence|ences)?|contrast(?:s|ed|ing)?|"
                   r"unlike|whereas|while|however|on the other hand|in comparison|"
                   r"rather than|in contrast|more than|less than)\b",
    },
    "因果": {
        "aliases": ("因果", "原因", "结果", "causality", "cause", "effect"),
        "pattern": r"\b(?:because(?: of)?|due to|owing to|therefore|thus|"
                   r"consequently|as a result|results? (?:in|from)|"
                   r"leads? to|led to|caus(?:e|es|ed|ing)|"
                   r"the reason (?:is|for)|so that)\b",
    },
    "让步": {
        "aliases": ("让步", "concession"),
        "pattern": r"\b(?:although|though|even though|even if|despite|"
                   r"in spite of|nevertheless|nonetheless|however|yet)\b",
    },
    "转折": {
        "aliases": ("转折", "转变", "转折关系"),
        "pattern": r"\b(?:however|but|yet|nevertheless|nonetheless|"
                   r"on the other hand|in contrast|whereas)\b",
    },
    "否定": {
        "aliases": ("否定", "否认", "排除", "negation", "negative"),
        "pattern": r"\b(?:not|no|never|none|neither|nor|nothing|"
                   r"nobody|nowhere|without|hardly|rarely|seldom|"
                   r"fail(?:s|ed|ing)? to|lack(?:s|ed|ing)?|"
                   r"rule(?:s|d|ing)? out|unlikely|unable|"
                   r"(?:is|are|was|were|do|does|did|can|could|would|"
                   r"should|has|have|had)n['’]t)\b",
    },
    "相似与类比": {
        "aliases": ("相似", "类比", "相同", "similarity", "analogy"),
        "pattern": r"\b(?:similarly|likewise|similar to|the same as|"
                   r"resembl(?:e|es|ed|ing)|comparable to|in the same way|"
                   r"just as|analogous to|have .{1,50} in common)\b",
    },
    "条件与假设": {
        "aliases": ("条件", "假设", "conditional", "hypothesis"),
        "pattern": r"\b(?:if|unless|provided (?:that)?|providing (?:that)?|"
                   r"on condition that|as long as|in the event that|"
                   r"suppos(?:e|ing)|were .{1,45} to)\b",
    },
    "程度与范围限制": {
        "aliases": ("程度", "范围限制", "限定", "范围", "限制"),
        "pattern": r"\b(?:only|mainly|mostly|partly|largely|some|most|"
                   r"all|few|many|generally|typically|rarely|relatively|"
                   r"at least|at most|up to|no more than|no less than)\b",
    },
    "解释与定义": {
        "aliases": ("解释", "定义", "释义", "definition", "explanation"),
        "pattern": r"\b(?:that is|in other words|meaning that|"
                   r"refers? to|defined as|known as|means? that|"
                   r"can be described as|is a term for)\b",
    },
    "举例与证据": {
        "aliases": ("举例", "例证", "证据", "example", "evidence"),
        "pattern": r"\b(?:for example|for instance|such as|"
                   r"examples? of|evidence|a study (?:found|showed|suggests?)|"
                   r"studies (?:found|showed|suggest)|illustrat(?:e|es|ed))\b",
    },
    "上义与下义": {
        "aliases": ("上义与下义", "上位词和下位词", "上位下位", "上下义",
                    "上义下义", "上义", "下义", "上位词", "下位词", "总分", "总类"),
        "pattern": r"\b(?:such as|types? of|kinds? of|categories of|"
                   r"includ(?:e|es|ed|ing)|consists? of|compris(?:e|es|ed|ing)|"
                   r"among (?:them|these)|a form of|a type of)\b",
    },
    "并列与补充": {
        "aliases": ("并列", "补充", "递进", "addition", "parallel"),
        "pattern": r"\b(?:and|also|in addition|additionally|moreover|"
                   r"furthermore|as well as|not only|both .{1,80} and|"
                   r"another|besides)\b",
    },
    "顺序与阶段": {
        "aliases": ("顺序", "阶段", "先后", "过程", "sequence", "chronology"),
        "pattern": r"\b(?:first|initially|subsequently|then|later|"
                   r"before|after|following|followed by|eventually|"
                   r"finally|previously|prior to|at the same time)\b",
    },
    "目的与手段": {
        "aliases": ("目的", "手段", "方法", "purpose", "means"),
        "pattern": r"\b(?:in order to|so as to|so that|with the aim of|"
                   r"for the purpose of|enabl(?:e|es|ed|ing)|"
                   r"by (?:using|making|doing|creating|building))\b",
    },
    "观点与态度": {
        "aliases": ("观点", "态度", "立场", "保留态度", "opinion", "attitude"),
        "pattern": r"\b(?:claim(?:s|ed)?|suggest(?:s|ed)?|argu(?:e|es|ed)|"
                   r"believ(?:e|es|ed)|think(?:s)?|thought|"
                   r"may|might|perhaps|possibly|appear(?:s|ed)? to|"
                   r"likely|unlikely|seem(?:s|ed)?)\b",
    },
    "变化与趋势": {
        "aliases": ("变化", "趋势", "增长", "下降", "trend", "change"),
        "pattern": r"\b(?:increas(?:e|es|ed|ing)|decreas(?:e|es|ed|ing)|"
                   r"declin(?:e|es|ed|ing)|ris(?:e|es|en|ing)|rose|"
                   r"fall(?:s|en|ing)?|fell|grow(?:s|n|ing)?|grew|"
                   r"reduc(?:e|es|ed|ing)|remain(?:s|ed)? stable|"
                   r"shift(?:s|ed|ing)?|chang(?:e|es|ed|ing))\b",
    },
    "问题与解决": {
        "aliases": ("问题与解决", "解决问题", "问题", "解决", "困难", "problem", "solution"),
        "pattern": r"\b(?:problems?|challenges?|difficult(?:y|ies)|"
                   r"solutions?|address(?:es|ed|ing)?|overcom(?:e|es|ing)|"
                   r"overcame|resolv(?:e|es|ed|ing)|prevent(?:s|ed|ing)?)\b",
    },
}


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def parse_pages(text):
    parts = re.split(r"(?m)^===== PAGE (\d+) =====\s*$", text)
    return {int(parts[i]): parts[i + 1].strip() for i in range(1, len(parts), 2)}


def excerpt(text, start, end=None):
    pos = text.lower().find(start.lower())
    if pos < 0:
        raise ValueError(f"找不到边界：{start}")
    stop = text.lower().find(end.lower(), pos + len(start)) if end else -1
    if end and stop < 0:
        raise ValueError(f"找不到结束边界：{end}")
    return text[pos:stop if stop >= 0 else None].strip()


def build(db, pdf, ocr):
    if not pdf.is_file() or not ocr.is_file():
        raise FileNotFoundError("找不到 PDF 或 OCR 文件")
    pages = parse_pages(ocr.read_text(encoding="utf-8"))
    if any(n not in pages for n in range(18, 31)):
        raise ValueError("OCR 缺少试点页面")
    # Validate all boundaries before replacing the existing index.
    groups = [(p, typ, lo, hi, page, excerpt(pages[page], start, end))
              for p, typ, lo, hi, page, start, end in GROUPS]
    passages = []
    for passage, nums in [(1, (18, 19)), (2, (23, 24)), (3, (26, 27))]:
        for page in nums:
            text = pages[page]
            if page in (18, 23, 26):
                text = excerpt(text, TITLES[passage])
            passages.append((passage, page, text))
    db.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(db)) as con, con:
        con.executescript("""
        DROP TABLE IF EXISTS meta;
        DROP TABLE IF EXISTS sources;
        DROP TABLE IF EXISTS search_index;
        CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE sources (
          id INTEGER PRIMARY KEY, passage INTEGER NOT NULL, page INTEGER NOT NULL,
          kind TEXT NOT NULL, question_type TEXT, q_start INTEGER, q_end INTEGER,
          text TEXT NOT NULL
        );
        CREATE VIRTUAL TABLE search_index USING fts5(text, content='sources', content_rowid='id');
        """)
        con.executemany("INSERT INTO meta VALUES (?,?)", [
            ("pdf_path", str(pdf.resolve())), ("pdf_sha256", digest(pdf)),
            ("ocr_path", str(ocr.resolve())), ("ocr_sha256", digest(ocr)),
            ("scope", "剑桥雅思16 Test 1 阅读"),
        ])
        con.executemany(
            "INSERT INTO sources (passage,page,kind,text) VALUES (?,?,'passage',?)",
            passages)
        con.executemany(
            "INSERT INTO sources (passage,question_type,q_start,q_end,page,text,kind) "
            "VALUES (?,?,?,?,?,?,'question')", groups)
        con.execute("INSERT INTO search_index(search_index) VALUES('rebuild')")
    return len(passages), len(groups)


def search(con, query):
    query = query.strip()
    if not query:
        return [], "请输入题型或英文词句。"
    lowered = query.lower()
    if any(x in lowered for x in UNSUPPORTED):
        return [], "此原型尚不能验证语义、双重否定、相似表达或跨页句，请换用题型或英文词面查询。"
    found = [(typ, alias) for typ, aliases in ALIASES.items()
             for alias in aliases if alias in lowered]
    kinds = sorted({typ for typ, _ in found})
    if len(kinds) > 1:
        return [], "暂不支持同时筛选多种题型，请分别查询。"
    clean = lowered
    for _, alias in sorted(found, key=lambda item: len(item[1]), reverse=True):
        clean = clean.replace(alias, " ")
    remaining_chinese = re.sub(
        r"找一组|找一篇|找一些|正文包含|包含|文章|句子|原句|题组|阅读|"
        r"找|有|的|中|且|并|和|及|带|含|与", "", clean)
    if re.search(r"[\u4e00-\u9fff]", remaining_chinese):
        return [], "查询包含尚不支持的中文条件，请只输入题型和英文词面，避免遗漏筛选条件。"
    terms = re.findall(r"[a-z0-9_]+", clean)
    if not kinds and not terms:
        return [], "未识别题型或英文词面；本地原型不支持开放中文语义搜索。"
    if terms:
        # Literal tokens only; never accept raw FTS operators from the query.
        expr = " AND ".join('"' + t.replace('"', '""') + '"' for t in terms)
        matches = con.execute(
            "SELECT s.* FROM sources s JOIN search_index f ON f.rowid=s.id "
            "WHERE search_index MATCH ? AND s.kind='passage' ORDER BY s.passage,s.page",
            (expr,)).fetchall()
    else:
        matches = []
    if kinds:
        groups = con.execute(
            "SELECT * FROM sources WHERE kind='question' AND question_type=? ORDER BY passage,page",
            (kinds[0],)).fetchall()
        if terms:
            by_passage = {}
            for row in matches:
                by_passage.setdefault(row["passage"], []).append(row)
            results = [(group, by_passage[group["passage"]])
                       for group in groups if group["passage"] in by_passage]
        else:
            results = [(group, []) for group in groups]
    else:
        results = [(row, []) for row in matches]
    return results[:5], ("英文词均出现在同一正文页即可，不要求相邻、顺序一致或处于同一句；不判断语义。" if terms else
                         "按人工核对的题型和题组范围筛选。")


def logic_query(query):
    """Recognize a category only if no other condition is silently discarded."""
    lowered = query.lower().strip()
    found = []
    for name, config in LOGIC.items():
        for alias in config["aliases"]:
            pattern = (r"(?<![a-z])" + re.escape(alias) + r"(?![a-z])"
                       if alias.isascii() else re.escape(alias))
            if re.search(pattern, lowered):
                found.append((name, alias, pattern))
    names = {name for name, _, _ in found}
    if not names:
        return None, None
    if len(names) != 1:
        return None, "暂不支持同时查询多种逻辑，请分别查询。"
    remaining = lowered
    for _, _, pattern in sorted(found, key=lambda x: len(x[1]), reverse=True):
        remaining = re.sub(pattern, " ", remaining)
    remaining = re.sub(r"我想|希望|帮我|找出|找一篇|找一些|找几句|找一组|给我|"
                       r"正文包含|包含|文章|表达|逻辑|关系|句子|句式|原句|"
                       r"相关|有关|类型|材料|例子|例句|搜索|查找|"
                       r"找|的|和|与|是|有|中|含|类|既|又|且|并", "", remaining)
    if re.search(r"[a-z0-9\u4e00-\u9fff]", remaining):
        return None, "暂不支持逻辑分类与其他条件组合，请先单独查询逻辑类型。"
    return next(iter(names)), None


def sentences(text, passage, page):
    """Page-local OCR segmentation; no inference across page boundaries."""
    lines = text.splitlines()
    clean = []
    for line in lines:
        line = line.strip()
        if (not line or line in ("Reading", "Test 1", "Test  1", TITLES[passage])
                or re.fullmatch(r"\d{1,3}", line)
                or re.fullmatch(r"[A-G]", line)):
            continue
        clean.append(line)
    text = " ".join(clean)
    # Protect common titles from being treated as sentence endings.
    chunks = re.split(r'(?<!\bDr)(?<!\bMr)(?<!\bMrs)(?<!\bMs)'
                      r'(?<=[.!?])(?=[\s”’"\']|$)\s+', text)
    return [chunk.strip() for chunk in chunks if chunk.strip()]


def sentence_search(con, query, category=None, passages=None):
    terms = re.findall(r"[a-z0-9_]+", query.lower()) if category is None else []
    if category is None and not terms:
        return [], 0
    pattern = re.compile(LOGIC[category]["pattern"], re.IGNORECASE) if category else None
    matches = []
    for row in con.execute("SELECT * FROM sources WHERE kind='passage' ORDER BY passage,page"):
        if passages is not None and row["passage"] not in passages:
            continue
        parts = sentences(row["text"], row["passage"], row["page"])
        for index, sentence in enumerate(parts):
            hit = pattern.search(sentence) if pattern else None
            words = set(re.findall(r"[a-z0-9_]+", sentence.lower()))
            if (pattern and not hit) or (not pattern and not all(t in words for t in terms)):
                continue
            matches.append({
                "row": row, "sentence": sentence,
                "cue": hit.group(0) if hit else ", ".join(terms),
                "before": parts[index - 1] if index else "",
                "after": parts[index + 1] if index + 1 < len(parts) else "",
            })
    return matches[:100], len(matches)


def page_html(db, q, library="", term="", library_notice=""):
    library_path = db.with_name("phrase-libraries.sqlite")
    library_names = {"sentence": "句型库", "expression": "地道表达库"}
    if library and library not in library_names:
        raise ValueError("未知词库")
    with closing(sqlite3.connect(db)) as con:
        con.row_factory = sqlite3.Row
        meta = dict(con.execute("SELECT key,value FROM meta"))
        current = Path(meta["pdf_path"])
        if not current.is_file() or digest(current) != meta["pdf_sha256"]:
            return "<h1>来源文件校验失败</h1><p>PDF 不存在或已变化，请重新导入后再查询。</p>"
        found_types = [(typ, alias) for typ, aliases in ALIASES.items()
                       for alias in aliases if alias in q.lower()]
        types = {typ for typ, _ in found_types}
        logic_part = q.lower()
        for _, alias in sorted(found_types, key=lambda x: len(x[1]), reverse=True):
            logic_part = logic_part.replace(alias, " ")
        category, category_error = logic_query(logic_part)
        sentence_results = []
        results = []
        group_by_passage = {}
        if library:
            category = library_names[library]
            matched = libraries.matching_entries(library_path, library, term)
            if matched:
                all_matches = []
                for row in con.execute(
                        "SELECT * FROM sources WHERE kind='passage' ORDER BY passage,page"):
                    parts = sentences(row["text"], row["passage"], row["page"])
                    for index, sentence in enumerate(parts):
                        for entry in matched:
                            hit = re.search(entry["pattern"], sentence, re.IGNORECASE)
                            if hit:
                                all_matches.append({
                                    "row": row, "sentence": sentence,
                                    "cue": f'{entry["label"]}：{hit.group(0)}',
                                    "before": parts[index - 1] if index else "",
                                    "after": parts[index + 1] if index + 1 < len(parts) else "",
                                })
                sentence_results = all_matches[:100]
                message = (f"“{term}”匹配 {len(matched)} 个词库条目，"
                           f"在当前试点语料找到 {len(all_matches)} 条候选句，最多展示前 100 条。"
                           "按线索匹配，可能误判或漏掉变体。")
            else:
                message = (f"“{term}”未匹配{category}的条目；这不代表语料中不存在类似用法。"
                           "可点击下面的条目，或添加自己的名称和英文检索词。")
        elif len(types) > 1:
            message = "暂不支持同时筛选多种题型，请分别查询。"
        elif category_error:
            message = category_error
        elif category:
            if types:
                typ = next(iter(types))
                groups = con.execute(
                    "SELECT * FROM sources WHERE kind='question' AND question_type=? "
                    "ORDER BY passage,page", (typ,)).fetchall()
                for group in groups:
                    group_by_passage.setdefault(group["passage"], []).append(group)
            sentence_results, total = sentence_search(
                con, q, category, set(group_by_passage) if types else None)
            scope = f"与“{typ}”同篇的" if types else ""
            message = (f"{scope}“{category}”找到 {total} 条候选句，最多展示前 100 条。"
                       "按语言线索召回，并非语义确认；请结合上下文和原页判断。")
        elif q:
            results, message = search(con, q)
            # Plain English word searches should also show sentences, not only pages.
            if re.fullmatch(r"[a-zA-Z0-9_ ]+", q.strip()) and not any(
                    alias in q.lower() for aliases in ALIASES.values() for alias in aliases):
                sentence_results, total = sentence_search(con, q)
                results = []
                message = (f"按同一句中的词面找到 {total} 条候选句，最多展示前 100 条。"
                           "多词不要求相邻或按顺序。")
        else:
            message = "输入逻辑类型、题型或英文词句开始搜索。"
    esc = html.escape
    cards = []
    for item in sentence_results:
        row = item["row"]
        context = " ".join(part for part in
                           (item["before"], item["sentence"], item["after"]) if part)
        groups_html = "".join(
            f'<p>同篇题组：{esc(group["question_type"])}，'
            f'{group["q_start"]}–{group["q_end"]} 题 · '
            f'<a href="/pdf#page={group["page"]}" target="_blank">'
            f'打开题组原页（PDF 第 {group["page"]} 页）</a></p>'
            f'<details><summary>查看题组 OCR 转写（未逐字核对）</summary>'
            f'<pre>{esc(group["text"])}</pre></details>'
            for group in group_by_passage.get(row["passage"], []))
        cards.append(
            f'<article><h2>{esc(category or "词面")}候选句 · Passage {row["passage"]}</h2>'
            f'<p>{esc(TITLES[row["passage"]])} · 线索：{esc(item["cue"])}</p>'
            f'<p><a href="/article?passage={row["passage"]}">查看本文句型和地道表达</a></p>'
            f'{groups_html}'
            f'<blockquote>{esc(item["sentence"])}</blockquote>'
            f'<p>OCR 转写，未经逐字核对；逻辑及断句可能有误。</p>'
            f'<p><a href="/pdf#page={row["page"]}" target="_blank">打开 PDF 物理第 '
            f'{row["page"]} 页（印刷页 {row["page"] - 2}）</a></p>'
            f'<details><summary>查看同页相邻句与整页 OCR</summary>'
            f'<p>{esc(context)}</p><pre>{esc(row["text"])}</pre></details></article>')
    for row, related in results:
        label = (f'{row["question_type"]} · {row["q_start"]}–{row["q_end"]}题'
                 if row["kind"] == "question" else "正文词面命中")
        def ref(r):
            url = "/pdf#page=" + str(r["page"])
            return (f'<p><a href="{url}" target="_blank">打开 PDF 物理第 {r["page"]} 页'
                    f'（印刷页 {r["page"] - 2}）</a></p>'
                    f'<details><summary>查看 OCR 转写（未逐字核对）</summary>'
                    f'<pre>{esc(r["text"])}</pre></details>')
        cards.append(f'<article><h2>{esc(label)} · Passage {row["passage"]}</h2>'
                     f'<p>{esc(TITLES[row["passage"]])}</p>'
                     f'<p><a href="/article?passage={row["passage"]}">'
                     f'查看本文句型和地道表达</a></p>{ref(row)}'
                     + "".join("<h3>同篇正文词面命中</h3>" + ref(r) for r in related)
                     + "</article>")
    if (q or library) and not cards and not category_error:
        cards.append("<p>当前试点范围没有可展示结果；这不代表全书无匹配。</p>")
    categories = " · ".join(
        f'<a href="/?{urlencode({"q": name})}">{esc(name)}</a>' for name in LOGIC)
    type_options = "".join(f'<option value="{esc(name, quote=True)}">{esc(name)}</option>'
                           for name in ALIASES)
    logic_options = "".join(f'<option value="{esc(name, quote=True)}">{esc(name)}</option>'
                            for name in LOGIC)
    library_sections = []
    for kind, name in library_names.items():
        links = " · ".join(
            f'<a href="/?{urlencode({"library": kind, "term": entry["label"]})}">'
            f'{esc(entry["label"])}{"（自定义）" if entry["custom"] else ""}</a>'
            for entry in libraries.entries(library_path, kind))
        library_sections.append(
            f'<section><h2>{name}</h2>'
            f'<form><input type="hidden" name="library" value="{kind}">'
            f'<input name="term" maxlength="100" required '
            f'placeholder="搜索{name}条目，例如 {"比较级" if kind == "sentence" else "carry out"}">'
            f'<button>查找例句</button></form>'
            f'<p>已保存的检索条目：{links}</p>'
            f'<details><summary>添加自定义条目</summary>'
            f'<form method="post" action="/library">'
            f'<input type="hidden" name="library" value="{kind}">'
            f'<p><label>名称 <input name="label" maxlength="100" required '
            f'placeholder="例如：我的常用搭配"></label></p>'
            f'<p><label>英文检索词 <input name="phrase" maxlength="150" required '
            f'placeholder="例如：take part in"></label></p>'
            f'<p>按完整连续词面查找；不自动识别变形或带占位符的句型。</p>'
            f'<button>保存条目</button></form></details></section>')
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>雅思备课素材试点</title>
<style>body{{font:16px/1.6 system-ui;max-width:900px;margin:2rem auto;padding:0 1rem;color:#253047}}
input{{width:70%;padding:.7rem}}button{{padding:.7rem}}article{{border:1px solid #ccd4df;
border-radius:10px;padding:1rem;margin:1rem 0}}pre{{white-space:pre-wrap;overflow-wrap:anywhere}}
.notice{{background:#fff3d6;padding:1rem}}a{{color:#1455ae}}
section{{border:1px solid #ccd4df;border-radius:10px;padding:1rem;margin:1rem 0}}</style></head><body>
<h1>雅思备课素材检索 · 试点</h1>
<p>范围：剑桥雅思 16 Test 1 阅读，PDF 物理第 18–30 页。</p>
<div class="notice">题型与页码已按原页核对；文字为既有 OCR 转写，未逐字校对，可能有错漏。
请打开原页核对，不要将转写当作已确认引文。逻辑分类基于线索召回，不保证语义正确；跨页句识别尚未实现。</div>
<p><strong>逻辑分类：</strong>{categories}</p>
<form><input name="q" value="{esc(q, quote=True)}" placeholder="例如：判断题 因果、标题匹配 对比、however">
<button>搜索</button></form>
<form><p>组合查询：
<select name="question_type" required><option value="">选择题型</option>{type_options}</select>
<select name="logic" required><option value="">选择逻辑</option>{logic_options}</select>
<button>搜索同篇素材</button></p></form>
<h2>检索结果</h2><p>{esc(library_notice)}</p><p>{esc(message)}</p>{''.join(cards)}
<h2>句型与表达词库</h2><p>词库保存检索条目，不代表条目在当前试点语料中一定有例句。</p>
{''.join(library_sections)}
</body></html>"""


def article_html(db, passage):
    """Browse detected catalog entries for a single source passage."""
    if passage not in TITLES:
        raise ValueError("未知篇章")
    esc = html.escape
    with closing(sqlite3.connect(db)) as con:
        con.row_factory = sqlite3.Row
        meta = dict(con.execute("SELECT key,value FROM meta"))
        pdf = Path(meta["pdf_path"])
        if not pdf.is_file() or digest(pdf) != meta["pdf_sha256"]:
            return "<h1>来源文件校验失败</h1><p>PDF 不存在或已变化，请重新导入后再查询。</p>"
        sources = con.execute(
            "SELECT * FROM sources WHERE kind='passage' AND passage=? ORDER BY page",
            (passage,)).fetchall()
        if not sources:
            raise ValueError("篇章尚未导入")
        groups = con.execute(
            "SELECT * FROM sources WHERE kind='question' AND passage=? ORDER BY page,q_start",
            (passage,)).fetchall()
    parts_by_page = [(row, sentences(row["text"], passage, row["page"])) for row in sources]
    sections = []
    for kind, name in (("sentence", "句型"), ("expression", "地道表达")):
        entries_html = []
        for entry in libraries.entries(db.with_name("phrase-libraries.sqlite"), kind):
            matches = []
            pattern = re.compile(entry["pattern"], re.IGNORECASE)
            for row, parts in parts_by_page:
                for index, sentence in enumerate(parts):
                    hit = pattern.search(sentence)
                    if not hit:
                        continue
                    context = " ".join(
                        parts[i] for i in (index - 1, index, index + 1)
                        if 0 <= i < len(parts))
                    matches.append(
                        f'<li><blockquote>{esc(sentence)}</blockquote>'
                        f'<p>线索：{esc(hit.group(0))} · OCR 转写，待核对 · '
                        f'<a href="/pdf#page={row["page"]}" target="_blank">'
                        f'PDF 第 {row["page"]} 页（印刷页 {row["page"] - 2}）</a></p>'
                        f'<details><summary>查看同页上下文</summary>'
                        f'<p>{esc(context)}</p></details></li>')
            if matches:
                entries_html.append(
                    f'<details><summary>{esc(entry["label"])}'
                    f'{"（自定义）" if entry["custom"] else ""} · {len(matches)} 条候选句'
                    f'</summary><ol>{"".join(matches)}</ol></details>')
        sections.append(
            f'<section><h2>{name} · {len(entries_html)} 个匹配条目</h2>'
            + ("".join(entries_html) if entries_html else
               "<p>已保存条目在本文未找到匹配；不代表本文没有此类用法。</p>")
            + "</section>")
    group_links = " · ".join(
        f'{esc(g["question_type"])} {g["q_start"]}–{g["q_end"]} 题 '
        f'<a href="/pdf#page={g["page"]}" target="_blank">题组原页</a>'
        for g in groups)
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>本文句型和地道表达</title>
<style>body{{font:16px/1.6 system-ui;max-width:900px;margin:2rem auto;padding:0 1rem;color:#253047}}
section{{border:1px solid #ccd4df;border-radius:10px;padding:1rem;margin:1rem 0}}
details{{margin:.8rem 0}}summary{{cursor:pointer;font-weight:600}}a{{color:#1455ae}}
.notice{{background:#fff3d6;padding:1rem}}</style></head><body>
<p><a href="/">返回搜索与词库</a></p><h1>本文句型和地道表达</h1>
<p>剑桥雅思 16 · Test 1 · Passage {passage} · {esc(TITLES[passage])}</p>
<p>{group_links}</p><div class="notice">仅展示已保存词库条目在本文的词面候选，并非完整分类。
OCR、断句和匹配都可能有误；请展开上下文并核对原页。只检查当前页，不识别跨页句。</div>
{''.join(sections)}<p>可返回首页的句型库和表达库添加条目，再回来查看本文。</p>
</body></html>"""


def serve(db, host, port):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            parsed = urlparse(self.path)
            if parsed.path == "/article":
                try:
                    value = parse_qs(parsed.query).get("passage", [""])[0]
                    body = article_html(db, int(value)).encode()
                except ValueError:
                    self.send_error(404, "Passage not found")
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if parsed.path == "/pdf":
                with closing(sqlite3.connect(db)) as con:
                    meta = dict(con.execute("SELECT key,value FROM meta"))
                path = Path(meta["pdf_path"])
                if not path.is_file() or digest(path) != meta["pdf_sha256"]:
                    self.send_error(409, "PDF source changed or missing")
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/pdf")
                self.send_header("Content-Length", str(path.stat().st_size))
                self.end_headers()
                try:
                    with path.open("rb") as f:
                        for block in iter(lambda: f.read(1024 * 1024), b""):
                            self.wfile.write(block)
                except (BrokenPipeError, ConnectionResetError):
                    # Browsers may cancel a PDF download when the tab closes.
                    pass
                return
            if parsed.path != "/":
                self.send_error(404)
                return
            params = parse_qs(parsed.query)
            q = params.get("q", [""])[0][:500]
            library = params.get("library", [""])[0]
            term = params.get("term", [""])[0][:100]
            if library and library not in libraries.BUILTINS:
                self.send_error(400, "Invalid library")
                return
            if not q and ("question_type" in params or "logic" in params):
                typ = params.get("question_type", [""])[0]
                logic = params.get("logic", [""])[0]
                if typ not in ALIASES or logic not in LOGIC:
                    self.send_error(400, "Invalid question type or logic category")
                    return
                q = typ + " " + logic
            body = page_html(db, q, library, term).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            if urlparse(self.path).path != "/library":
                self.send_error(404)
                return
            # Browser forms must originate from this loopback service.
            port = self.server.server_address[1]
            valid_origins = {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}
            if self.headers.get("Origin") not in valid_origins:
                self.send_error(403, "Invalid origin")
                return
            if self.headers.get_content_type() != "application/x-www-form-urlencoded":
                self.send_error(415)
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 8192:
                    raise ValueError("无效的表单大小")
                data = parse_qs(self.rfile.read(length).decode("utf-8"))
                kind = data.get("library", [""])[0]
                label = libraries.save(db.with_name("phrase-libraries.sqlite"), kind,
                                       data.get("label", [""])[0],
                                       data.get("phrase", [""])[0])
            except (ValueError, UnicodeDecodeError):
                self.send_error(400, "Invalid library entry")
                return
            self.send_response(303)
            self.send_header("Location", "/?" + urlencode({"library": kind, "term": label}))
            self.end_headers()
    print(f"打开 http://{host}:{port}", flush=True)
    ThreadingHTTPServer((host, port), Handler).serve_forever()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("import", "serve"))
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--pdf", type=Path, default=DEFAULT_PDF)
    parser.add_argument("--ocr", type=Path, default=DEFAULT_OCR)
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    if args.command == "import":
        p, g = build(args.db, args.pdf, args.ocr)
        print(f"已导入 {p} 个正文页片段、{g} 个题组，范围：Test 1 阅读。")
    else:
        if not args.db.is_file():
            parser.error("请先运行 python3 app.py import")
        serve(args.db, "127.0.0.1", args.port)


if __name__ == "__main__":
    main()
