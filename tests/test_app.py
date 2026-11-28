import sqlite3
import tempfile
import unittest
from pathlib import Path

import app
import libraries


class PilotTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.pdf = root / "source.pdf"
        self.pdf.write_bytes(b"test-pdf")
        self.ocr = root / "source.txt"
        pages = {n: f"Content page {n}" for n in range(18, 31)}
        pages[18] = (app.TITLES[1] + "\nA polar bear however. "
                     "Unlike brown bears, polar bears swim. "
                     "The ice melted because temperatures rose.")
        pages[19] = "More polar bears."
        pages[23] = app.TITLES[2] + "\nPyramid however."
        pages[24] = "Pyramid text."
        pages[26] = app.TITLES[3] + "\nAutomation."
        pages[27] = "More work."
        for _, _, _, _, n, start, _ in app.GROUPS:
            pages[n] += "\n" + start + "\nQuestion body"
        self.ocr.write_text("".join(
            f"\n===== PAGE {n} =====\n{text}\n" for n, text in pages.items()),
            encoding="utf-8")
        self.db = root / "index.sqlite"
        self.assertEqual(app.build(self.db, self.pdf, self.ocr), (6, 8))
        self.con = sqlite3.connect(self.db)
        self.con.row_factory = sqlite3.Row

    def tearDown(self):
        self.con.close()
        self.temp.cleanup()

    def test_topic_type(self):
        rows, _ = app.search(self.con, "标题匹配")
        self.assertEqual([(r["passage"], r["page"]) for r, _ in rows], [(2, 22)])

    def test_combination_same_passage(self):
        rows, _ = app.search(self.con, "判断题 however")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0]["passage"], 1)
        self.assertEqual([r["page"] for r in rows[0][1]], [18])
        self.assertEqual(app.search(self.con, "判断题 pyramid")[0], [])
        self.assertEqual(len(app.search(self.con, "找一篇有判断题且正文包含however的文章")[0]), 1)
        self.assertFalse(app.search(self.con, "环境主题的判断题")[0])

    def test_no_match_and_unknown(self):
        self.assertEqual(app.search(self.con, "xyzzy_nonexistent_987654")[0], [])
        rows, message = app.search(self.con, "保留态度")
        self.assertFalse(rows)
        self.assertIn("尚不能", message)
        rows, message = app.search(self.con, "环保主题")
        self.assertFalse(rows)
        self.assertIn("不支持", message)

    def test_aliases_and_limit(self):
        self.assertEqual(app.search(self.con, "人物观点匹配")[0][0][0]["page"], 30)
        self.assertEqual(app.search(self.con, "however")[0][0][0]["page"], 18)
        self.assertIn("不支持", app.search(self.con, "判断题 标题匹配")[1])

    def test_hash_and_html_escaping(self):
        html = app.page_html(self.db, '<script>alert("x")</script>')
        self.assertNotIn("<script>", html)
        self.pdf.write_bytes(b"changed")
        self.assertIn("来源文件校验失败", app.page_html(self.db, "判断题"))

    def test_logic_aliases_return_sentence_and_source(self):
        for query in ("对比", "comparison", "comparision", "unlike", "我想找对比关系的句子"):
            category, error = app.logic_query(query)
            self.assertEqual((category, error), ("对比", None))
            rows, total = app.sentence_search(self.con, query, category)
            self.assertGreaterEqual(total, 1)
            hit = next(r for r in rows if r["cue"].lower() == "unlike")
            self.assertEqual(hit["row"]["page"], 18)
            self.assertEqual(hit["sentence"], "Unlike brown bears, polar bears swim.")
            self.assertIn("because", hit["after"])
        category, _ = app.logic_query("因果")
        results, _ = app.sentence_search(self.con, "因果", category)
        self.assertEqual(results[0]["sentence"], "The ice melted because temperatures rose.")
        self.assertIsNotNone(app.logic_query("环境主题的对比")[1])
        self.assertIsNotNone(app.logic_query("对比和因果")[1])

    def test_sentence_html_and_plain_word(self):
        page = app.page_html(self.db, "comparision")
        self.assertIn("Unlike brown bears, polar bears swim.", page)
        self.assertIn("/pdf#page=18", page)
        self.assertIn("OCR 转写", page)
        page = app.page_html(self.db, "melted")
        self.assertIn("The ice melted because temperatures rose.", page)
        self.assertNotIn("Unlike brown bears", page.split("<blockquote>")[1].split("</blockquote>")[0])

    def test_expanded_logic_categories(self):
        examples = {
            "否定": ("negative", "Researchers failed to find evidence."),
            "转折": ("转折", "However, this is uncertain."),
            "让步": ("让步", "Although it was cold, they swam."),
            "相似与类比": ("类比", "This is similar to the first method."),
            "条件与假设": ("假设", "Unless temperatures rise, ice remains."),
            "程度与范围限制": ("范围限制", "Only some animals migrate."),
            "解释与定义": ("解释", "This means that the species is protected."),
            "举例与证据": ("举例", "For example, bears use tools."),
            "上义与下义": ("上下义", "The group includes polar bears."),
            "并列与补充": ("并列", "The group also includes bears."),
            "顺序与阶段": ("顺序", "Initially, the group used tools."),
            "目的与手段": ("目的", "They worked in order to survive."),
            "观点与态度": ("保留态度", "It may suggest a different outcome."),
            "变化与趋势": ("趋势", "The population increased."),
            "问题与解决": ("解决问题", "Researchers addressed the problem."),
        }
        import re
        for category, (query, sentence) in examples.items():
            with self.subTest(category=category):
                self.assertEqual(app.logic_query(query), (category, None))
                self.assertIsNotNone(re.search(app.LOGIC[category]["pattern"], sentence, re.I))
        self.assertIsNotNone(app.logic_query("双重否定")[1])
        self.assertIsNotNone(app.logic_query("否定的环境主题")[1])
        html = app.page_html(self.db, "")
        self.assertIn("上义与下义", html)
        self.assertIn("并列与补充", html)

    def test_type_and_logic_require_same_passage(self):
        page = app.page_html(self.db, "找一篇有判断题且包含对比句子的文章")
        self.assertIn("Unlike brown bears, polar bears swim.", page)
        self.assertIn("同篇题组：判断题", page)
        self.assertIn("/pdf#page=20", page)
        self.assertIn("/pdf#page=18", page)
        self.assertNotIn("Pyramid however.", page)
        page = app.page_html(self.db, "标题匹配 因果")
        self.assertIn("没有可展示结果", page)
        self.assertNotIn("The ice melted because", page)
        self.assertIn("其他条件", app.page_html(self.db, "环境主题的判断题和对比"))
        self.assertIn("多种题型", app.page_html(self.db, "判断题 标题匹配 对比"))
        self.assertIn('name="question_type"', page)
        self.assertIn('name="logic"', page)

    def test_libraries_search_and_persist_separately(self):
        page = app.page_html(self.db, "", "sentence", "比较级")
        self.assertIn("句型库", page)
        self.assertIn("已保存的检索条目", page)
        self.assertIn("地道表达库", page)
        path = self.db.with_name("phrase-libraries.sqlite")
        libraries.save(path, "expression", "测试搭配", "polar bears")
        libraries.save(path, "expression", "测试搭配", "polar bears")
        page = app.page_html(self.db, "", "expression", "测试搭配")
        self.assertIn("Unlike brown bears, polar bears swim.", page)
        self.assertIn("/pdf#page=18", page)
        self.assertEqual(len(libraries.matching_entries(path, "expression", "测试搭配")), 1)
        self.assertEqual(len(libraries.matching_entries(path, "sentence", "测试搭配")), 0)
        app.build(self.db, self.pdf, self.ocr)
        self.assertEqual(len(libraries.matching_entries(path, "expression", "测试搭配")), 1)

    def test_library_validation_and_safe_rendering(self):
        path = self.db.with_name("phrase-libraries.sqlite")
        with self.assertRaises(ValueError):
            libraries.save(path, "expression", "bad", "(a+)+")
        libraries.save(path, "sentence", "<script>x</script>", "polar bear")
        page = app.page_html(self.db, "", "sentence", "<script>x</script>")
        self.assertNotIn("<script>", page)
        self.assertIn("&lt;script&gt;", page)

    def test_article_view_is_scoped_and_expandable(self):
        path = self.db.with_name("phrase-libraries.sqlite")
        libraries.save(path, "expression", "极熊表达", "polar bears")
        result_page = app.page_html(self.db, "", "expression", "极熊表达")
        self.assertIn('href="/article?passage=1"', result_page)
        page = app.article_html(self.db, 1)
        self.assertIn("极熊表达", page)
        self.assertIn("Unlike brown bears, polar bears swim.", page)
        self.assertIn('href="/pdf#page=18"', page)
        self.assertIn("判断题 1–7 题", page)
        self.assertIn("<details><summary>", page)
        other = app.article_html(self.db, 2)
        self.assertNotIn("极熊表达", other)
        self.assertNotIn("Unlike brown bears", other)
        self.assertIn("标题匹配 14–20 题", other)
        with self.assertRaises(ValueError):
            app.article_html(self.db, 4)

    def test_missing_boundary_does_not_replace_index(self):
        self.ocr.write_text("===== PAGE 18 =====\nno", encoding="utf-8")
        with self.assertRaises(ValueError):
            app.build(self.db, self.pdf, self.ocr)
        self.assertEqual(self.con.execute("SELECT count(*) FROM sources").fetchone()[0], 14)


if __name__ == "__main__":
    unittest.main()
