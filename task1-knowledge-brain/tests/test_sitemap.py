from pathlib import Path

import pytest

from knowledge_brain.ingestion.sitemap import PageKind, SitemapError, classify_url, parse_sitemap

HOSTS = {"support.brilliantdirectories.com"}
XML = (Path(__file__).parent / "fixtures" / "sitemap_sample.xml").read_text()


def test_classifies_every_url_kind():
    base = "https://support.brilliantdirectories.com/support"
    assert classify_url(f"{base}/home") == (PageKind.HOME, None)
    assert classify_url(f"{base}/solutions") == (PageKind.HOME, None)
    assert classify_url(f"{base}/solutions/12000001520") == (PageKind.CATEGORY, "12000001520")
    assert classify_url(f"{base}/solutions/folders/12000005788") == (PageKind.FOLDER, "12000005788")
    assert classify_url(f"{base}/solutions/articles/5000674165-how-refunds-work") == (PageKind.ARTICLE, "5000674165")
    assert classify_url(f"{base}/solutions/articles/12000078317") == (PageKind.ARTICLE, "12000078317")  # no slug
    assert classify_url(f"{base}/login")[0] is PageKind.OTHER


def test_parses_dedupes_and_never_leaves_the_allowed_host():
    result = parse_sitemap(XML, HOSTS)
    articles = result.articles
    urls = [e.url for e in articles]
    assert len(articles) == 3                                   # fragment duplicate collapsed, host case normalised
    assert "https://support.brilliantdirectories.com/support/solutions/articles/12000043478-setting-up-one-time-payments" in urls
    assert not any("evil.example.com" in e.url for e in result.entries)
    reasons = {reason for _, reason in result.skipped}
    assert {"duplicate", "host not allowed", "invalid or non-http(s) URL"} <= reasons   # nothing vanishes silently


def test_lastmod_is_kept_or_none():
    by_id = {e.item_id: e for e in parse_sitemap(XML, HOSTS).articles}
    assert by_id["5000674165"].lastmod == "2026-06-04T14:16:19-07:00"
    assert by_id["12000043478"].lastmod is None


def test_sitemap_index_returns_children():
    xml = """<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
      <sitemap><loc>https://example.com/a.xml</loc></sitemap><sitemap><loc>https://example.com/b.xml</loc></sitemap></sitemapindex>"""
    parsed = parse_sitemap(xml)
    assert parsed.child_sitemaps == ["https://example.com/a.xml", "https://example.com/b.xml"] and not parsed.entries


@pytest.mark.parametrize("bad", ["", "<urlset>", "<html></html>", "not xml at all"])
def test_malformed_sitemaps_raise_a_clear_error(bad):
    with pytest.raises(SitemapError):
        parse_sitemap(bad)


def test_xml_entities_are_not_expanded():
    xxe = """<?xml version="1.0"?><!DOCTYPE urlset [<!ENTITY x SYSTEM "file:///etc/passwd">]>
    <urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><url><loc>https://support.brilliantdirectories.com/support/solutions/articles/1-a&x;</loc></url></urlset>"""
    try:
        parsed = parse_sitemap(xxe, HOSTS)
    except SitemapError:
        return
    assert all("root:" not in e.url for e in parsed.entries)
