"""Local sentence-pattern and expression catalogs.

Built-in patterns are limited recall cues. User-added entries are literal phrases,
not executable regular expressions; they live separately from the corpus index.
"""
from contextlib import closing
import re
import sqlite3


BUILTINS = {
    "sentence": [
        ("not only ... but also", r"\bnot only\b.{0,180}\bbut (?:also|more importantly)\b",
         "not only, but also, 不仅而且"),
        ("比较级 + than", r"\b(?:more|less|better|worse|greater|smaller|larger|"
                      r"higher|lower|longer|shorter)\b.{0,80}\bthan\b", "比较级, than, 比较"),
        ("被动结构（部分）", r"\b(?:is|are|was|were|be|been|being)\s+"
                         r"(?:\w+ed|built|made|known|found|seen|given|written|shown)\b",
         "被动语态, 被动结构, passive"),
        ("条件句 if", r"\bif\b", "条件句, if"),
        ("让步状语从句", r"\b(?:although|though|even though)\b", "让步状语从句, although"),
        ("there is / are", r"\bthere (?:is|are|was|were)\b", "there be, 存在句"),
        ("形式主语 it", r"\bit (?:is|was|seems|appears)\b.{0,80}\b(?:that|to)\b",
         "形式主语, it is that"),
        ("as ... as", r"\bas\b.{1,80}\bas\b", "as as, 同级比较"),
    ],
    "expression": [
        ("carry out · 短语动词", r"\b(?:carry|carries|carried|carrying)\s+out\b",
         "carry out, carried out, 执行, 开展"),
        ("lead to · 动词搭配", r"\b(?:lead|leads|led|leading)\s+to\b",
         "lead to, led to, 导致"),
        ("result in / from · 动词搭配", r"\bresult(?:s|ed|ing)?\s+(?:in|from)\b",
         "result in, result from, 导致, 由...引起"),
        ("take into account · 动词搭配", r"\b(?:take|takes|took|taken|taking)\s+"
                                      r"(?:\w+\s+){0,4}into (?:account|consideration)\b",
         "take into account, taken into consideration, 考虑"),
        ("make use of · 动词搭配", r"\b(?:make|makes|made|making)\s+use of\b",
         "make use of, 利用"),
        ("shed light on · 习语", r"\b(?:shed|sheds|shedding)\s+light on\b",
         "shed light on, 阐明"),
        ("on the other hand · 固定表达", r"\bon the other hand\b",
         "on the other hand, 另一方面"),
        ("be capable of · 固定搭配", r"\b(?:is|are|was|were|be|been)\s+capable of\b",
         "capable of, 有能力"),
        ("as a result · 固定表达", r"\bas a result\b", "as a result, 结果"),
    ],
}


def entries(path, kind):
    if kind not in BUILTINS:
        raise ValueError("未知词库")
    builtins = [{"label": label, "pattern": pattern, "aliases": aliases, "custom": False}
                for label, pattern, aliases in BUILTINS[kind]]
    if not path.exists():
        return builtins
    with closing(sqlite3.connect(path)) as con:
        rows = con.execute(
            "SELECT label, phrase FROM entries WHERE kind=? ORDER BY id", (kind,)).fetchall()
    return builtins + [{"label": label, "pattern": literal_pattern(phrase),
                        "aliases": phrase, "custom": True} for label, phrase in rows]


def literal_pattern(phrase):
    words = phrase.split()
    return r"(?<!\w)" + r"\s+".join(re.escape(word) for word in words) + r"(?!\w)"


def save(path, kind, label, phrase):
    label = label.strip()
    phrase = " ".join(phrase.split())
    if kind not in BUILTINS or not label or not phrase:
        raise ValueError("请填写词库、名称和英文检索词。")
    if len(label) > 100 or len(phrase) > 150:
        raise ValueError("名称最多 100 字，检索词最多 150 字。")
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9'’ -]*", phrase):
        raise ValueError("检索词只支持英文、空格、连字符和撇号；请勿使用占位符。")
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as con, con:
        con.execute("CREATE TABLE IF NOT EXISTS entries ("
                    "id INTEGER PRIMARY KEY, kind TEXT NOT NULL, label TEXT NOT NULL, "
                    "phrase TEXT NOT NULL, UNIQUE(kind, label, phrase))")
        con.execute("INSERT OR IGNORE INTO entries(kind,label,phrase) VALUES (?,?,?)",
                    (kind, label, phrase))
    return label


def matching_entries(path, kind, term):
    term = " ".join(term.lower().split())
    if not term:
        return []
    # Exact label/alias and substring matching. No automatic semantic expansion.
    return [item for item in entries(path, kind)
            if term in item["label"].lower() or term in item["aliases"].lower()]
