"""サイト指定Web検索のテスト。"""

import web_search


class FakeDDGS:
    queries = []

    def text(self, query, region, max_results):
        self.queries.append((query, region, max_results))
        return [{"title": "結果", "href": "https://x.com/example", "body": "本文"}]


def test_search_web_ddg_adds_site_filters(monkeypatch):
    fake = FakeDDGS()
    monkeypatch.setattr(web_search, "DDGS", lambda: fake)

    result = web_search.search_web_ddg(
        "話題のキーワード",
        max_results=5,
        sites=("x.com", "twitter.com"),
    )

    query, region, max_results = fake.queries[-1]
    assert query == "(site:x.com OR site:twitter.com) 話題のキーワード"
    assert region == "jp-jp"
    assert max_results == 5
    assert "https://x.com/example" in result


def test_search_web_ddg_ignores_unknown_sites(monkeypatch):
    fake = FakeDDGS()
    monkeypatch.setattr(web_search, "DDGS", lambda: fake)

    web_search.search_web_ddg("キーワード", sites=("not-allowed.example",))

    assert fake.queries[-1][0] == "キーワード"


def test_web_search_result_classifies_sources_and_marks_external_data(monkeypatch):
    class SocialDDGS:
        def text(self, *_args, **_kwargs):
            return [{
                "title": "公開投稿",
                "href": "https://x.com/example",
                "body": "投稿内容",
                "date": "2026-12-29",
            }]

    monkeypatch.setattr(web_search, "DDGS", SocialDDGS)
    result = web_search.search_web_ddg_result("話題")
    context = web_search.format_search_context(result)

    assert result.status == "ok"
    assert result.items[0].source_type == "SNS・掲示板"
    assert "未検証データ" in context
    assert "2026-12-29" in context


def test_web_search_failure_is_not_reported_as_empty_results(monkeypatch):
    class FailedDDGS:
        def text(self, *_args, **_kwargs):
            raise RuntimeError("offline")

    monkeypatch.setattr(web_search, "DDGS", FailedDDGS)
    result = web_search.search_web_ddg_result("話題")

    assert result.status == "error"
    assert "offline" in result.error
    assert "結果は見つかりませんでした" not in web_search.format_search_context(result)
