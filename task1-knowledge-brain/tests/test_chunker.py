from knowledge_brain.ingestion.models import Block, ImageRef, ParsedArticle, Section
from knowledge_brain.retrieval.chunker import ChunkConfig, chunk_article

P = lambda t: Block(kind="paragraph", text=t)


def article(*sections: Section) -> ParsedArticle:
    return ParsedArticle(article_id="42", url="https://h.test/a/42", title="Refunds", sections=list(sections))


def words(n: int, tag: str = "w") -> str:
    return " ".join(f"{tag}{i}" for i in range(n))


def test_splits_at_headings_and_records_the_heading_path():
    a = article(Section(None, blocks=[P(words(60, "intro"))]),
                Section("Issuing a refund", 2, [P(words(60, "refund"))]),
                Section("Failed payments", 2, [P(words(60, "failed"))]))
    chunks = chunk_article(a, cfg=ChunkConfig(min_chars=10))
    assert [c.heading_path for c in chunks] == [[], ["Issuing a refund"], ["Failed payments"]]
    assert all(c.title == "Refunds" and c.url == "https://h.test/a/42" for c in chunks)
    assert chunks[1].embedding_text().startswith("Refunds > Issuing a refund\n")


def test_chunk_ids_are_stable_so_reingesting_replaces_rather_than_duplicates():
    a = article(Section("A", 2, [P(words(80))]), Section("B", 2, [P(words(80))]))
    ids1 = [c.chunk_id for c in chunk_article(a, cfg=ChunkConfig(min_chars=10))]
    ids2 = [c.chunk_id for c in chunk_article(a, cfg=ChunkConfig(min_chars=10))]
    assert ids1 == ids2 == ["42:0", "42:1"]


def test_tiny_sections_merge_instead_of_becoming_useless_chunks():
    a = article(Section("Big", 2, [P(words(120))]), Section("Tiny", 2, [P("See above.")]))
    chunks = chunk_article(a)
    assert len(chunks) == 1 and "See above." in chunks[0].text and "Tiny" in chunks[0].text


def test_long_section_is_split_without_cutting_a_list_and_with_overlap():
    steps = "\n".join(f"{i}. step number {i} " + "x" * 80 for i in range(1, 6))
    a = article(Section("Setup", 2, [P("Intro paragraph " + "y" * 300), Block("list", steps), P("Closing paragraph " + "z" * 300),
                                     Block("list", steps)]))
    cfg = ChunkConfig(max_chars=900, min_chars=10, overlap_chars=60)
    chunks = chunk_article(a, cfg=cfg)
    assert len(chunks) >= 2
    for c in chunks:
        assert len(c.text) <= cfg.max_chars + cfg.overlap_chars + 10
        # a list is never cut: if one step number appears, the whole 5-step list is there
        if "step number 1" in c.text:
            assert "step number 5" in c.text
    assert "zzzzzzzz" in chunks[-1].text or "zzzzzzzz" in chunks[-2].text


def test_split_table_repeats_its_header_row():
    rows = ["Setting | Value"] + [f"option{i} | value{i}" + "." * 60 for i in range(40)]
    tbl = Block("table", "\n".join(rows), header=rows[0])
    chunks = chunk_article(article(Section("Options", 2, [tbl])), cfg=ChunkConfig(max_chars=600, min_chars=10))
    assert len(chunks) > 1
    assert all(c.text.startswith("Setting | Value") for c in chunks)
    body_rows = [r for c in chunks for r in c.text.split("\n") if r.startswith("option")]
    assert len(body_rows) == 40                                              # no row lost or duplicated


def test_screenshots_are_attached_and_descriptions_become_searchable_text():
    img = ImageRef("111", "https://cdn/x.png", context_before="Open Settings")
    a = article(Section("Close account", 2, [P("Go to Account » Manage Account. " + words(50)), Block("image", image=img)]))
    plain = chunk_article(a, cfg=ChunkConfig(min_chars=10))[0]
    assert plain.image_ids == ["111"] and "Screenshot" not in plain.text      # reference kept even without a description
    described = chunk_article(a, {"111": "Button labelled 'Close My Account' in the left sidebar"}, ChunkConfig(min_chars=10))[0]
    assert "Close My Account" in described.text and described.image_ids == ["111"]
    assert "Close My Account" in described.embedding_text()


def test_empty_article_yields_no_chunks():
    assert chunk_article(article(Section(None, blocks=[]))) == []
