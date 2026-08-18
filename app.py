import tempfile
from pathlib import Path

import streamlit as st

from align import AlignedItem
from compare import build_comparison
from doc_model import extract_doc_content
from page_model import FetchError, fetch_page_content
from report_builder import build_report

st.set_page_config(page_title="Copy Review", page_icon="📝", layout="centered")

st.title("📝 Copy Review")
st.write(
    "Paste a live Databricks customer-story URL and upload the revised authoring .docx. "
    "This tool compares them field by field — Meta Title, Hero Headline, Stat 1, "
    "Section 2, Web Filters, and so on — and hands back a Word doc with the changes "
    "marked inline."
)

with st.form("compare_form"):
    url = st.text_input("Live page URL", placeholder="https://www.databricks.com/customers/...")
    uploaded_file = st.file_uploader("Revised authoring .docx", type=["docx"])
    with st.expander("Advanced options"):
        threshold = st.slider(
            "Match sensitivity",
            min_value=0.30,
            max_value=0.90,
            value=0.50,
            step=0.05,
            help=(
                "How similar two paragraphs/section headlines must be to be treated as "
                "the same one, just edited. Lower catches more heavily-rewritten "
                "paragraphs but risks pairing unrelated ones; higher is stricter."
            ),
        )
    submitted = st.form_submit_button("Compare", type="primary")

if submitted:
    if not url or not uploaded_file:
        st.error("Please provide both a URL and a .docx file.")
        st.stop()

    with st.spinner("Fetching the live page..."):
        try:
            page = fetch_page_content(url)
        except FetchError as exc:
            st.error(str(exc))
            st.stop()

    if not page.hero_headline and not page.sections:
        st.error(
            "Couldn't find the expected customer-story layout on that page "
            "(no hero headline or body sections). Double-check the URL."
        )
        st.stop()

    with st.spinner("Reading the uploaded document..."):
        tmp_dir = Path(tempfile.mkdtemp(prefix="copy-review-"))
        doc_path = tmp_dir / "uploaded.docx"
        doc_path.write_bytes(uploaded_file.getvalue())
        try:
            doc = extract_doc_content(str(doc_path))
        except Exception as exc:  # noqa: BLE001 - surface any python-docx parse error to the user
            st.error(f"Couldn't read that .docx file: {exc}")
            st.stop()

    if not doc.hero_headline and not doc.sections:
        st.error(
            "Couldn't find the expected fields in that document. Make sure it follows "
            "the customer-story authoring template (a 'Web page meta content' section "
            "with Placement / Notes / Content tables)."
        )
        st.stop()

    with st.spinner("Comparing content..."):
        report = build_comparison(page, doc, threshold=threshold)

    def count(items):
        return sum(1 for i in items if i.status not in ("same", "unverified"))

    seo_n = count(f.item for f in report.seo)
    hero_n = count(f.item for f in report.hero)
    quote_n = count(f.item for f in report.quote)
    intro_n = 1 if report.intro and report.intro.item.status != "same" else 0
    body_n = sum(
        (1 if s.headline_status != "same" else 0) + count(s.paragraphs) for s in report.sections
    )
    filters_n = sum(1 for wf in report.web_filters if wf.changed)
    total = seo_n + hero_n + quote_n + intro_n + body_n + filters_n

    cols = st.columns(6)
    for col, (label, n) in zip(
        cols,
        [("SEO", seo_n), ("Hero", hero_n), ("Quote", quote_n), ("Intro", intro_n), ("Body", body_n), ("Filters", filters_n)],
    ):
        col.metric(label, n)

    if not report.quote_available:
        st.warning(
            "The live page's pull quote appears to be rendered client-side and wasn't "
            "visible in the fetched HTML, so it couldn't be automatically verified — "
            "check it manually."
        )

    if total == 0:
        st.success("No differences detected — the document matches the live page.")
    else:
        st.subheader("Preview")

        def show_field(label, item):
            if item.status in ("same", "unverified"):
                return
            with st.container(border=True):
                st.markdown(f"**{label}**")
                if item.status == "modified":
                    st.markdown(f"Old: {item.old_text}")
                    st.markdown(f"New: {item.new_text}")
                elif item.status == "new":
                    st.markdown(f"New: {item.new_text}")
                elif item.status == "removed":
                    st.markdown(f"Removed: {item.old_text}")

        for f in report.seo + report.hero + report.quote:
            show_field(f.label, f.item)
        if report.intro:
            show_field("Intro Paragraph", report.intro.item)
        for s in report.sections:
            if s.headline_status != "same":
                headline_item = AlignedItem(
                    status=s.headline_status, old_text=s.page_headline, new_text=s.doc_headline
                )
                show_field(f"Section headline: {s.label}", headline_item)
        for wf in report.web_filters:
            if wf.changed:
                with st.container(border=True):
                    st.markdown(f"**{wf.label}**")
                    if wf.added:
                        st.markdown(f"Added: {', '.join(wf.added)}")
                    if wf.removed:
                        st.markdown(f"Removed: {', '.join(wf.removed)}")

    report_path = tmp_dir / "copy-review.docx"
    build_report(url, uploaded_file.name, report, str(report_path))

    st.download_button(
        "⬇️ Download copy review (.docx)",
        data=report_path.read_bytes(),
        file_name="copy-review.docx",
        mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )

st.divider()
with st.expander("How this works / limitations"):
    st.markdown(
        """
- **Live page**: fetched with a plain HTTP request. Meta Title/Description/OG tags
  come from `<head>`; Hero, Stats, Pull Quote, body sections, and the Details module
  (Industry/Use Case/Cloud/Product) come from specific selectors this tool targets on
  Databricks customer-story pages. Content rendered client-side by JavaScript (some
  pull-quote widgets, for example) won't be seen.
- **Uploaded doc**: read with `python-docx`. Everything above "Web page meta content"
  (Asana/Figma links, language, resources) is internal-only and ignored. Table rows are
  matched by their Placement-column label (Page Title, Hero headline, Stat 1 header,
  Industry, etc.) against a known field registry, so unrecognized rows are skipped
  automatically.
- **Web Filters** (Product / Use Case / Cloud): the app assumes a properly-finished doc
  has irrelevant options *deleted* from the list, so everything still present in that
  cell counts as "selected." A doc that still lists every possible option (not yet
  pruned) will show as very different from the page — that's expected, not a bug.
- **Fields with no live-page equivalent** — card description/CTA for the customer
  overview page, Explore More tiles, FAQ, Region, Content Type, Partners — are left
  out entirely, matching how these docs are actually used.
- This is a mechanical, rule-based comparison, not an AI review — it won't catch
  things like an inconsistent speaker name or a suspicious unit swap. Always skim the
  report before treating it as final.
        """
    )
