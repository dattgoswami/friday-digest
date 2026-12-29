"""The public newsletter, rendered as a self-contained HTML email.

Design language: a lab notebook's Friday page. Georgia carries the voice,
Menlo carries the evidence; one ferrum-oxide accent; and the signature element
is the filter ledger — the receipts row showing what this week's filter did
(scanned → matched → made the letter). Email-safe: single 600px column,
inline styles, dark-scheme overrides via a small <style> block.
"""

from __future__ import annotations

import html

from .textutils import display_date, inline_markdown_to_html, short_date, truncate

# Palette — notebook paper, writing ink, ferrum oxide.
PAPER = "#FBFAF7"
INK = "#1B2732"
BODY_INK = "#2A3540"
GRAPHITE = "#57626D"
OXIDE = "#A8431F"
HAIRLINE = "#DBD6CA"

SERIF = "Georgia, 'Iowan Old Style', 'Times New Roman', serif"
MONO = "Menlo, Consolas, 'SF Mono', 'Liberation Mono', monospace"


def _e(text: str) -> str:
    return html.escape(text, quote=False)


def _a(url: str) -> str:
    return html.escape(url, quote=True)


def _eyebrow(text: str, color: str = GRAPHITE) -> str:
    return (
        f'<div class="meta" style="font-family:{MONO};font-size:11px;'
        f"letter-spacing:2px;text-transform:uppercase;color:{color};"
        f'padding:0 0 10px 0;">{_e(text)}</div>'
    )


def _meta_line(item) -> str:
    bits = []
    if item.source:
        bits.append(_e(item.source))
    if item.published:
        bits.append(_e(short_date(item.published)))
    if item.kind == "repo":
        stars = item.extra.get("stars")
        if stars is not None:
            bits.append(f"★{stars}")
        lang = item.extra.get("language")
        if lang:
            bits.append(_e(lang))
    if item.kind == "paper":
        arxiv_id = item.extra.get("arxiv_id")
        if arxiv_id:
            bits.append(_e(arxiv_id))
    return " &nbsp;·&nbsp; ".join(bits)


def _item_block(item, *, lead: bool = False) -> str:
    title_size = "26px" if lead else "19px"
    body = item.blurb or item.note
    body_html = (
        inline_markdown_to_html(body)
        if body
        else f'<span class="meta" style="color:{GRAPHITE};">{_e(truncate(item.summary, 300))}</span>'
        if item.summary
        else ""
    )
    parts = [
        f'<div style="font-family:{SERIF};font-size:{title_size};line-height:1.25;'
        f'font-weight:bold;padding:0 0 6px 0;">'
        f'<a class="ink" href="{_a(item.url)}" style="color:{INK};text-decoration:none;">'
        f"{_e(item.title)}</a></div>"
    ]
    meta = _meta_line(item)
    if meta:
        parts.append(
            f'<div class="meta" style="font-family:{MONO};font-size:12px;'
            f'color:{GRAPHITE};padding:0 0 8px 0;">{meta}</div>'
        )
    if body_html:
        parts.append(
            f'<div class="body" style="font-family:{SERIF};font-size:15px;'
            f'line-height:1.55;color:{BODY_INK};">{body_html}</div>'
        )
    return "".join(parts)


def _ledger_row(segments: list[tuple[str, str]]) -> str:
    """The signature: the week's filter, as receipts."""
    if not segments:
        return ""
    cells = "&nbsp;&nbsp;·&nbsp;&nbsp;".join(
        f'<span class="accent" style="color:{OXIDE};font-weight:bold;">{_e(num)}</span>'
        f'&nbsp;<span class="meta" style="color:{GRAPHITE};">{_e(label)}</span>'
        for num, label in segments
    )
    return f"""
    <tr><td class="rule" style="border-top:1px solid {HAIRLINE};border-bottom:1px solid {HAIRLINE};padding:12px 2px;">
      <div class="meta" style="font-family:{MONO};font-size:12px;letter-spacing:1px;color:{GRAPHITE};padding:0 0 6px 0;">THE WEEK, FILTERED</div>
      <div style="font-family:{MONO};font-size:13px;line-height:1.7;">{cells}</div>
    </td></tr>"""


def render_issue_html(bundle) -> str:
    b = bundle
    date_str = display_date(b.date)
    preheader_bits = []
    if b.featured:
        preheader_bits.append(b.featured.title)
    for _, items in b.sections:
        preheader_bits.extend(i.title for i in items[:2])
    preheader = _e(truncate(" · ".join(preheader_bits), 180))

    rows: list[str] = []

    # Masthead
    rows.append(f"""
    <tr><td style="padding:34px 2px 0 2px;">
      <div style="font-family:{MONO};font-size:13px;letter-spacing:4px;text-transform:uppercase;color:{INK};font-weight:bold;">
        {_e(b.name)}</div>
      <div class="rule" style="border-bottom:3px solid {INK};margin:10px 0 1px 0;"></div>
      <div class="rule" style="border-bottom:1px solid {HAIRLINE};margin:0 0 10px 0;"></div>
      <div class="meta" style="font-family:{MONO};font-size:12px;color:{GRAPHITE};">
        <span class="accent" style="color:{OXIDE};font-weight:bold;">&#8470;&nbsp;{b.number}</span>
        &nbsp;·&nbsp; {_e(date_str)}{f"&nbsp;·&nbsp; by {_e(b.author)}" if b.author else ""}
      </div>
    </td></tr>""")

    if b.ledger:
        rows.append(f'<tr><td style="padding:18px 0 0 0;"></td></tr>')
        rows.append(_ledger_row(b.ledger))

    if b.intro:
        rows.append(f"""
    <tr><td style="padding:22px 2px 0 2px;">
      <div class="body" style="font-family:{SERIF};font-size:16px;line-height:1.6;color:{BODY_INK};">
        {inline_markdown_to_html(b.intro)}</div>
    </td></tr>""")

    if b.featured:
        rows.append(f"""
    <tr><td style="padding:28px 0 0 0;">
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>
        <td class="accent-border" style="border-left:3px solid {OXIDE};padding:4px 0 4px 16px;">
          {_eyebrow("Featured", OXIDE)}
          {_item_block(b.featured, lead=True)}
        </td>
      </tr></table>
    </td></tr>""")

    for label, items in b.sections:
        if not items:
            continue
        rows.append(f"""
    <tr><td style="padding:30px 2px 0 2px;">
      <div class="rule" style="border-bottom:1px solid {HAIRLINE};padding:0 0 6px 0;">
        {_eyebrow(f"{label} — {len(items)}")}
      </div>
    </td></tr>""")
        for item in items:
            rows.append(f"""
    <tr><td style="padding:18px 2px 0 2px;">{_item_block(item)}</td></tr>""")

    sources_line = (
        f"Assembled by cron · filtered by hand · {_e(b.author or 'the editor')}"
        if b.author
        else "Assembled by cron · filtered by hand"
    )
    rows.append(f"""
    <tr><td style="padding:36px 2px 40px 2px;">
      <div class="rule" style="border-top:3px solid {INK};margin:0 0 1px 0;"></div>
      <div class="rule" style="border-top:1px solid {HAIRLINE};margin:0 0 12px 0;"></div>
      <div class="meta" style="font-family:{MONO};font-size:11px;letter-spacing:1px;color:{GRAPHITE};line-height:1.8;">
        {sources_line}<br>
        You are reading {_e(b.name)} — one page, once a week, receipts included.
      </div>
    </td></tr>""")

    body_rows = "".join(rows)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<title>{_e(b.name)} — &#8470;{b.number}</title>
<style>
  body {{ margin:0; padding:0; }}
  a.ink:hover {{ color:{OXIDE} !important; }}
  @media (prefers-color-scheme: dark) {{
    .bg {{ background:#12181D !important; }}
    .ink, a.ink {{ color:#E8E4DA !important; }}
    .body, .body a {{ color:#C9CDD2 !important; }}
    .meta {{ color:#8E99A3 !important; }}
    .rule {{ border-color:#2B343C !important; }}
    .accent {{ color:#D97A45 !important; }}
    .accent-border {{ border-color:#D97A45 !important; }}
  }}
  @media only screen and (max-width: 620px) {{
    .container {{ width:100% !important; }}
    .pad {{ padding-left:16px !important; padding-right:16px !important; }}
  }}
</style>
</head>
<body class="bg" style="background:{PAPER};margin:0;padding:0;">
<div style="display:none;max-height:0;overflow:hidden;">{preheader}</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" class="bg" style="background:{PAPER};">
  <tr><td align="center" class="pad" style="padding:0 24px;">
    <table role="presentation" width="600" cellpadding="0" cellspacing="0" class="container ink" style="width:600px;max-width:600px;color:{INK};">
      {body_rows}
    </table>
  </td></tr>
</table>
</body>
</html>
"""


def render_issue_text(bundle) -> str:
    b = bundle
    lines = [f"{b.name.upper()} — No. {b.number} — {display_date(b.date)}"]
    if b.author:
        lines.append(f"by {b.author}")
    lines.append("=" * 60)
    if b.ledger:
        lines.append(
            "THE WEEK, FILTERED: "
            + " · ".join(f"{num} {label}" for num, label in b.ledger)
        )
        lines.append("")
    if b.intro:
        lines.append(b.intro)
        lines.append("")
    if b.featured:
        lines.append("FEATURED")
        lines.extend(_text_item(b.featured))
        lines.append("")
    for label, items in b.sections:
        if not items:
            continue
        lines.append(f"{label.upper()} ({len(items)})")
        lines.append("-" * 40)
        for item in items:
            lines.extend(_text_item(item))
        lines.append("")
    lines.append("-" * 60)
    lines.append(f"You are reading {b.name} — one page, once a week.")
    return "\n".join(lines) + "\n"


def _text_item(item) -> list[str]:
    out = [f"* {item.title}"]
    meta_bits = [bit for bit in (item.source, short_date(item.published) if item.published else "") if bit]
    if meta_bits:
        out.append("  " + " · ".join(meta_bits))
    body = item.blurb or item.note
    if body:
        out.append(f"  {body}")
    out.append(f"  {item.url}")
    return out


def render_issue_markdown(bundle) -> str:
    b = bundle
    lines = [f"# {b.name} — №{b.number} — {display_date(b.date)}", ""]
    if b.ledger:
        lines.append(
            "*The week, filtered: "
            + " · ".join(f"**{num}** {label}" for num, label in b.ledger)
            + "*"
        )
        lines.append("")
    if b.intro:
        lines.append(b.intro)
        lines.append("")
    if b.featured:
        lines.append("## ⭐ Featured")
        lines.extend(_md_item(b.featured))
        lines.append("")
    for label, items in b.sections:
        if not items:
            continue
        lines.append(f"## {label} ({len(items)})")
        lines.append("")
        for item in items:
            lines.extend(_md_item(item))
        lines.append("")
    return "\n".join(lines)


def _md_item(item) -> list[str]:
    meta_bits = [bit for bit in (item.source, short_date(item.published) if item.published else "") if bit]
    meta = " — " + " · ".join(meta_bits) if meta_bits else ""
    out = [f"- **[{item.title}]({item.url})**{meta}"]
    body = item.blurb or item.note
    if body:
        out.append(f"  {body}")
    return out
