from pathlib import Path

import pytest

from knowledge_brain.ingestion.parser import ParseError, parse_article

FIX = Path(__file__).parent / "fixtures"
URL = "https://support.brilliantdirectories.com/support/solutions/articles/12000034561-cancellations-from-member-s-perspective"


@pytest.fixture
def html() -> str:
    return (FIX / "article_cancellations.html").read_text()


def all_text(article) -> str:
    return "\n".join(b.text for s in article.sections for b in s.blocks)


def test_extracts_title_id_and_breadcrumb(html):
    a = parse_article(html, URL, lastmod="2026-06-02T10:38:08-07:00")
    assert a.title == "Cancellations from Member's Perspective"
    assert a.article_id == "12000034561"
    assert (a.category, a.category_id) == ("Finance", "12000001520")      # "Section: " prefix removed
    assert (a.folder, a.folder_id) == ("General Billing", "12000005788")
    assert a.keywords == ["cancellation", "cancel", "account", "member"]
    assert a.lastmod == "2026-06-02T10:38:08-07:00" and not a.warnings


def test_keeps_only_content_screenshots_and_drops_banners(html):
    a = parse_article(html, URL)
    assert [i.image_id for i in a.images] == ["12152561733", "12168706805", "12089850622"]
    joined = " ".join(i.url for i in a.images)
    assert "countdownmail" not in joined and "wp-content" not in joined and "/hit" not in joined


def test_each_screenshot_keeps_its_surrounding_text(html):
    first, second, third = parse_article(html, URL).images
    assert first.context_before.startswith("Account » Manage Account » Close My Account")
    assert second.context_before.startswith("Next, they can choose to close the account")
    assert "cancellation email" in third.context_before.lower() or "confirmation email" in third.context_before.lower()
    assert third.context_after.startswith("Find this email template")


def test_page_chrome_and_boilerplate_are_removed(html):
    text = all_text(parse_article(html, URL)).lower()
    for noise in ("was this article helpful", "related articles", "send feedback", "solution home",
                  "login", "for additional assistance", "link: https", "copyright", "holiday"):
        assert noise not in text, noise
    assert "does not always immediately close" in text                      # real content survives


def test_structure_headings_lists_and_tables_survive(html):
    a = parse_article(html, URL)
    headings = [s.heading for s in a.sections]
    assert headings == [None, "Member Cancellation Email", "Cancellations - Admin Perspective"]
    kinds = {b.kind for s in a.sections for b in s.blocks}
    assert {"paragraph", "list", "table", "image"} <= kinds
    table = next(b for s in a.sections for b in s.blocks if b.kind == "table")
    assert table.header == "Status | Meaning" and "Cancelled | Account closed" in table.text
    lst = next(b for s in a.sections for b in s.blocks if b.kind == "list")
    assert lst.text.startswith("- If the member is on a recurring subscription")


def test_content_hash_ignores_noise_but_detects_real_changes(html):
    base = parse_article(html, URL).content_hash
    assert parse_article(html.replace("TOKEN-AAA", "TOKEN-ZZZ"), URL).content_hash == base          # csrf token
    assert parse_article(html.replace("<p>Next,", "<p>   Next,\n"), URL).content_hash == base       # whitespace
    assert parse_article(html.replace("immediate.", "delayed."), URL).content_hash != base          # text
    assert parse_article(html.replace("12168706805", "99999999999"), URL).content_hash != base      # screenshot replaced


def test_missing_wrapper_falls_back_but_says_so():
    html = (FIX / "article_no_wrapper.html").read_text()
    a = parse_article(html, URL)
    assert "body_selector_fallback" in a.warnings                             # visible, not silent
    assert a.title and len(a.images) >= 1


def test_list_items_with_screenshots_keep_image_next_to_step():
    html = """<html><body><h1>T</h1><div class="article-body"><ol>
      <li>Open Settings <img src="https://s3.amazonaws.com/cdn.freshdesk.com/data/helpdesk/attachments/production/111/original/a.png"></li>
      <li>Click Save</li></ol></div></body></html>"""
    a = parse_article(html, "https://h.test/support/solutions/articles/7-t")
    blocks = [(b.kind, b.text) for s in a.sections for b in s.blocks]
    assert blocks[0] == ("list", "1. Open Settings")
    assert blocks[1][0] == "image"
    assert blocks[2] == ("list", "2. Click Save")
    assert a.images[0].context_before == "1. Open Settings"


@pytest.mark.parametrize("bad_html,url", [
    ("<html><body></body></html>", "https://h.test/support/solutions/articles/1-x"),
    ("<html><body><h1>Title only</h1><div class='article-body'> </div></body></html>", "https://h.test/support/solutions/articles/1-x"),
    ("<html><body><h1>No id</h1><p>text text text</p></body></html>", "https://h.test/support/home"),
])
def test_unusable_pages_raise_parse_error_not_garbage(bad_html, url):
    with pytest.raises(ParseError):
        parse_article(bad_html, url)


def test_real_live_cancellations_fixture():
    real = FIX / "real_cancellations.html"
    if not real.is_file():
        pytest.skip("real_cancellations.html fixture not present")
    a = parse_article(real.read_text(encoding="utf-8"), URL)
    assert a.article_id == "12000034561"
    assert a.category == "Finance" and a.folder == "General Billing"
    assert not a.warnings
    assert len(a.images) == 7
    assert any("Close My Account" in im.context_before for im in a.images)
