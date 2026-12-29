"""The `friday` command."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import webbrowser
from datetime import date
from pathlib import Path

from . import UserError, __version__, store
from . import cron as cron_mod
from . import digestgen, emailer, indeximport, newsletter, sources, templates
from .config import Config, find_workspace, init_workspace, load_config
from .textutils import (
    WEEKDAY_NAMES,
    bold,
    cyan,
    dim,
    display_date,
    from_iso,
    green,
    next_friday,
    now_utc,
    red,
    short_date,
    truncate,
    yellow,
)

KIND_ICONS = {"paper": "📄", "repo": "🆕", "release": "📦", "link": "🔗", "radar": "📡"}


def entry() -> None:
    sys.exit(main())


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args) or 0
    except UserError as exc:
        print(red(f"error: {exc}"), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print()
        return 130


def _config(args) -> Config:
    if getattr(args, "dir", None):
        root = Path(args.dir).expanduser().resolve()
    else:
        root = find_workspace()
    return load_config(root)


def _db(cfg: Config):
    return store.open_db(cfg.db_path)


# ---------------------------------------------------------------- commands

def cmd_init(args) -> int:
    root = Path(args.dir).expanduser() if args.dir else Path.cwd()
    path = init_workspace(root)
    print(f"created {path}")
    print("next steps:")
    print("  1. edit digest.toml — categories, keywords, watch list, feeds")
    print("  2. friday index import <path to your repo workspace or index.md>")
    print("  3. friday run            (first digest, manual)")
    print("  4. friday cron install   (make Friday cron's job — the streak only")
    print("     counts digests cron generated)")
    return 0


def cmd_scan(args) -> int:
    cfg = _config(args)
    conn = _db(cfg)
    reports = sources.scan_all(conn, cfg, force=args.force)
    total_new = 0
    for r in reports:
        total_new += r.new
        if r.error:
            status = red(f"error: {truncate(r.error, 120)}")
        else:
            bits = [f"+{r.new} new"]
            if r.dupes:
                bits.append(f"{r.dupes} seen")
            if r.note:
                bits.append(r.note)
            status = ", ".join(bits)
        print(f"  {r.source:<38} {status}")
    failed = sum(1 for r in reports if r.error)
    print(
        f"harvested {bold(str(total_new))} new items"
        + (f" ({failed} source(s) failed)" if failed else "")
    )
    all_failed = bool(reports) and failed == len(reports)
    return 1 if all_failed else 0


def cmd_add(args) -> int:
    cfg = _config(args)
    conn = _db(cfg)
    item_id, created, title = sources.capture(
        conn, args.url, note=args.note or "", title=args.title or ""
    )
    label = cyan(f"id {item_id}")
    if created:
        print(f"captured {label}: {title}")
        print(dim("it will appear in Friday's digest — back to the build."))
    else:
        print(f"already captured as {label}")
    return 0


def _print_digest_result(path, digest) -> None:
    s = digest.stats()
    print(f"digest for {bold(display_date(digest.issue_date))} → {path}")
    known_bit = (
        f" ({s['repos_known_excluded']} already indexed)"
        if s["repos_known_excluded"]
        else ""
    )
    print(
        f"  {s['papers_scanned']} papers scanned → {s['papers_shown']} matched · "
        f"{s['repos_shown']} new repos{known_bit} · {s['releases_shown']} releases · "
        f"{s['links_shown']} captured · {s['radar_scanned']} radar → {s['radar_shown']}"
    )
    filled = min(digest.streak, digest.unlock_required)
    meter = "●" * filled + "○" * max(digest.unlock_required - filled, 0)
    state = (
        green("newsletter unlocked")
        if digest.streak >= digest.unlock_required
        else yellow("newsletter locked")
    )
    print(
        f"  streak {meter} {digest.streak}/{digest.unlock_required} cron Fridays — {state}"
    )


def cmd_digest(args) -> int:
    cfg = _config(args)
    conn = _db(cfg)
    path, digest, markdown = digestgen.generate(
        conn,
        cfg,
        generated_by="manual",
        date_override=args.date,
        dry=args.dry,
    )
    if args.dry:
        print(markdown)
        return 0
    _print_digest_result(path, digest)
    if not digest.all_shown():
        print(dim("  (empty week — did you `friday scan` recently?)"))
    return 0


def cmd_run(args) -> int:
    cfg = _config(args)
    conn = _db(cfg)
    generated_by = "cron" if args.cron else "manual"
    stamp = now_utc().strftime("%Y-%m-%d %H:%M UTC")
    print(f"[{stamp}] friday run ({generated_by})")
    reports = sources.scan_all(conn, cfg)
    for r in reports:
        line = f"  {r.source:<38} +{r.new}"
        if r.error:
            line += f"  ERROR {truncate(r.error, 100)}"
        elif r.note:
            line += f"  ({r.note})"
        print(line)
    path, digest, _ = digestgen.generate(conn, cfg, generated_by=generated_by)
    _print_digest_result(path, digest)
    return 0


def cmd_open(args) -> int:
    cfg = _config(args)
    conn = _db(cfg)
    runs = store.runs_list(conn)
    if not runs:
        raise UserError("no digest yet — `friday run` generates the first one")
    path = Path(runs[0]["path"])
    if not path.exists():
        raise UserError(f"digest file missing: {path}")
    today = now_utc().astimezone(cfg.timezone)
    if today.weekday() != cfg.read_day and not args.now:
        read_day = WEEKDAY_NAMES[cfg.read_day].capitalize()
        today_name = WEEKDAY_NAMES[today.weekday()].capitalize()
        print(
            yellow(f"It's {today_name}.")
            + f" The digest is {read_day}-afternoon reading — that's the deal"
        )
        print(f"that keeps the week for the build. {dim(str(path))}")
        print(dim("`friday open --now` if you must."))
        return 1
    _open_file(path)
    print(f"opened {path}")
    return 0


def _open_file(path: Path) -> None:
    if sys.platform == "darwin":
        subprocess.run(["open", str(path)], check=False)
    elif sys.platform.startswith("linux"):
        subprocess.run(["xdg-open", str(path)], check=False)
    else:
        webbrowser.open(path.resolve().as_uri())


def cmd_status(args) -> int:
    cfg = _config(args)
    conn = _db(cfg)
    today = now_utc().astimezone(cfg.timezone).date()

    total = conn.execute("SELECT COUNT(*) AS n FROM items").fetchone()["n"]
    kept = conn.execute(
        "SELECT COUNT(*) AS n FROM items WHERE status = 'kept'"
    ).fetchone()["n"]
    known = store.known_repo_count(conn)
    runs = store.runs_list(conn)
    streak, required, unlocked = digestgen.unlock_state(conn, cfg, today)

    print(bold(f"{cfg.name} — status"))
    print(f"  workspace   {cfg.root}")
    print(f"  items       {total} harvested · {kept} kept · index knows {known} repos")
    if runs:
        last = runs[0]
        print(
            f"  last digest {last['issue_date']} ({last['generated_by']}) → {last['path']}"
        )
        print(f"  runs        {len(runs)} recorded")
    else:
        print("  last digest —")
    filled = min(streak, required)
    meter = "●" * filled + "○" * max(required - filled, 0)
    gate = green("UNLOCKED") if unlocked else yellow(f"locked ({streak}/{required})")
    print(f"  streak      {meter} {streak}/{required} consecutive cron Fridays")
    print(f"  newsletter  {gate}")
    draft = store.draft_issue(conn)
    if draft is not None:
        n_items = len(store.issue_items(conn, draft["id"]))
        number = draft["number"]
        print(f"  draft       №{number} for {draft['date']} · {n_items} items")
    cs = cron_mod.status()
    if cs["installed"]:
        state = "loaded" if cs["loaded"] else "installed but NOT loaded"
        print(f"  cron        LaunchAgent {state} ({cs['path']})")
    else:
        hint = dim("(the streak only counts cron digests)")
        print(f"  cron        not installed — `friday cron install` {hint}")
    print(f"  next friday {next_friday(today).isoformat()}")
    return 0


def cmd_list(args) -> int:
    cfg = _config(args)
    conn = _db(cfg)
    rows = store.items_recent(
        conn,
        kind=args.kind,
        status="kept" if args.kept else None,
        limit=args.limit,
    )
    if not rows:
        print("nothing here yet — `friday scan` harvests, `friday add <url>` captures")
        return 0
    for r in rows:
        icon = KIND_ICONS.get(r["kind"], "•")
        when = short_date(from_iso(r["published_at"] or r["fetched_at"]))
        marker = green("★") if r["status"] == "kept" else " "
        item_id = f"{r['id']:>5}"
        title = truncate(r["title"], 70)
        print(
            f"{cyan(item_id)} {icon} {marker} {when:>6}  {title:<70}  "
            f"{dim(truncate(r['source'], 24))}"
        )
    return 0


def cmd_show(args) -> int:
    cfg = _config(args)
    conn = _db(cfg)
    r = store.get_item(conn, args.id)
    if r is None:
        raise UserError(f"no item with id {args.id}")
    extra = json.loads(r["extra"] or "{}")
    authors = json.loads(r["authors"] or "[]")
    print(bold(r["title"]))
    print(f"  url        {r['url']}")
    print(f"  kind       {r['kind']} · source {r['source']}")
    if authors:
        print(f"  authors    {', '.join(authors)}")
    if r["published_at"]:
        print(f"  published  {r['published_at']}")
    print(f"  fetched    {r['fetched_at']}")
    status = r["status"]
    if status == "kept":
        status += f" (kept_at {r['kept_at']})" + (
            " · featured" if r["is_featured"] else ""
        )
    print(f"  status     {status}")
    if r["digest_date"]:
        print(f"  in digest  {r['digest_date']}")
    if r["issue_id"]:
        issue = store.get_issue(conn, r["issue_id"])
        if issue is not None:
            number = issue["number"]
            print(f"  issue      №{number} ({issue['status']})")
    if r["note"]:
        print(f"  note       {r['note']}")
    if r["blurb"]:
        print(f"  blurb      {r['blurb']}")
    if extra:
        interesting = {k: v for k, v in extra.items() if v not in ("", [], None, False)}
        if interesting:
            print(f"  extra      {json.dumps(interesting, ensure_ascii=False)}")
    if r["summary"]:
        print()
        print(truncate(r["summary"], 600))
    return 0


def _guard_not_published(conn, row) -> None:
    if row["issue_id"]:
        issue = store.get_issue(conn, row["issue_id"])
        if issue is not None and issue["status"] == "published":
            item_id = row["id"]
            number = issue["number"]
            raise UserError(
                f"item {item_id} is frozen inside published issue №{number}"
            )


def cmd_keep(args) -> int:
    cfg = _config(args)
    conn = _db(cfg)
    if args.blurb and len(args.ids) > 1:
        raise UserError("--blurb applies to a single item; keep them one at a time")
    if args.feature and len(args.ids) > 1:
        raise UserError("--feature applies to a single item")
    rows = []
    for item_id in args.ids:
        row = store.get_item(conn, item_id)
        if row is None:
            raise UserError(f"no item with id {item_id}")
        _guard_not_published(conn, row)
        rows.append(row)
    store.keep_items(conn, args.ids)
    if args.blurb:
        store.set_blurb(conn, args.ids[0], args.blurb)
    if args.feature:
        store.set_featured(conn, args.ids[0], True)
    flags = []
    if args.feature:
        flags.append("featured")
    if args.blurb:
        flags.append("blurbed")
    suffix = dim(f" ({', '.join(flags)})") if flags else ""
    for row in rows:
        label = cyan(f"id {row['id']}")
        print(f"kept {label}: {truncate(row['title'], 70)}{suffix}")
    return 0


def cmd_unkeep(args) -> int:
    cfg = _config(args)
    conn = _db(cfg)
    for item_id in args.ids:
        row = store.get_item(conn, item_id)
        if row is None:
            raise UserError(f"no item with id {item_id}")
        _guard_not_published(conn, row)
        store.unkeep_item(conn, item_id)
        print(f"unkept id {item_id}")
    return 0


def cmd_blurb(args) -> int:
    cfg = _config(args)
    conn = _db(cfg)
    row = store.get_item(conn, args.id)
    if row is None:
        raise UserError(f"no item with id {args.id}")
    _guard_not_published(conn, row)
    store.set_blurb(conn, args.id, " ".join(args.text))
    print(f"blurb set on id {args.id}")
    return 0


def cmd_feature(args) -> int:
    cfg = _config(args)
    conn = _db(cfg)
    row = store.get_item(conn, args.id)
    if row is None:
        raise UserError(f"no item with id {args.id}")
    _guard_not_published(conn, row)
    if row["status"] != "kept" and not args.off:
        raise UserError(f"item {args.id} is not kept — `friday keep {args.id}` first")
    store.set_featured(conn, args.id, not args.off)
    print(("featured" if not args.off else "unfeatured") + f" id {args.id}")
    return 0


# ------------------------------------------------------------ index commands

def cmd_index_import(args) -> int:
    cfg = _config(args)
    conn = _db(cfg)
    added, seen = indeximport.import_path(conn, Path(args.path))
    total = store.known_repo_count(conn)
    print(f"imported {added} new known repos ({seen} seen) — index now {total}")
    return 0


def cmd_index_add(args) -> int:
    cfg = _config(args)
    conn = _db(cfg)
    full = args.repo.strip()
    if full.count("/") != 1:
        raise UserError(f"expected owner/repo, got {full!r}")
    created = store.add_known_repo(conn, full, full.split("/")[-1], source="manual")
    print(("added " if created else "already known: ") + full)
    return 0


def cmd_index_list(args) -> int:
    cfg = _config(args)
    conn = _db(cfg)
    rows = store.known_repo_list(conn)
    for r in rows:
        if r["full_name"]:
            print(r["full_name"])
        else:
            print(f"{r['name']} {dim('(name only)')}")
    print(dim(f"{len(rows)} known repos"))
    return 0


# -------------------------------------------------------- newsletter commands

def cmd_nl_build(args) -> int:
    cfg = _config(args)
    conn = _db(cfg)
    issue, bundle, md_path, html_path = newsletter.build(
        conn,
        cfg,
        title=args.title or "",
        intro=args.intro or "",
        date_override=args.date,
        override=args.override,
    )
    n_items = sum(len(items) for _, items in bundle.sections) + (
        1 if bundle.featured else 0
    )
    number = bold(f"№{issue['number']}")
    print(f"issue {number} for {issue['date']} — {n_items} items")
    print(f"  subject  {newsletter.make_subject(cfg, issue)}")
    print(f"  markdown {md_path}")
    print(f"  html     {html_path}")
    print(
        dim("  preview: friday newsletter preview · go public: friday newsletter publish")
    )
    return 0


def cmd_nl_preview(args) -> int:
    cfg = _config(args)
    conn = _db(cfg)
    issue = newsletter.latest_issue(conn)
    if issue is None:
        raise UserError("no issue yet — `friday newsletter build` first")
    rows = store.issue_items(conn, issue["id"])
    if not rows:
        raise UserError("the issue is empty — keep some items first")
    bundle = newsletter.make_bundle(conn, cfg, issue, rows)
    _, html_path = newsletter.write_files(cfg, issue, bundle)
    webbrowser.open(html_path.resolve().as_uri())
    print(f"opened {html_path}")
    return 0


def cmd_nl_publish(args) -> int:
    cfg = _config(args)
    conn = _db(cfg)
    issue, subject, md_path, html_path = newsletter.publish(
        conn, cfg, override=args.override
    )
    number = issue["number"]
    print(green(f"published №{number} — {subject}"))
    print(f"  {md_path}")
    print(f"  {html_path}")
    print(dim("  email it: friday newsletter eml (or send, with SMTP configured)"))
    return 0


def _issue_email_parts(cfg, conn, args):
    issue = newsletter.latest_issue(conn)
    if issue is None:
        raise UserError("no issue yet — `friday newsletter build` first")
    rows = store.issue_items(conn, issue["id"])
    if not rows:
        raise UserError("the issue is empty")
    bundle = newsletter.make_bundle(conn, cfg, issue, rows)
    subject = newsletter.make_subject(cfg, issue)
    text = templates.render_issue_text(bundle)
    html = templates.render_issue_html(bundle)
    to = args.to or cfg.newsletter.to
    msg = emailer.build_email(
        subject=subject,
        text=text,
        html=html,
        from_addr=cfg.newsletter.from_addr,
        to=to,
    )
    return issue, msg


def cmd_nl_eml(args) -> int:
    cfg = _config(args)
    conn = _db(cfg)
    issue, msg = _issue_email_parts(cfg, conn, args)
    number = issue["number"]
    default_name = f"issue-{number:02d}-{issue['date']}.eml"
    out = Path(args.out) if args.out else cfg.newsletter_dir / default_name
    emailer.write_eml(msg, out)
    print(f"wrote {out} — open it in Mail, or import into Gmail as a draft")
    return 0


def cmd_nl_send(args) -> int:
    cfg = _config(args)
    conn = _db(cfg)
    today = now_utc().astimezone(cfg.timezone).date()
    newsletter.check_gate(conn, cfg, today, args.override)
    _, msg = _issue_email_parts(cfg, conn, args)
    print(emailer.send_smtp(msg))
    return 0


# ------------------------------------------------------------- cron commands

def cmd_cron_install(args) -> int:
    cfg = _config(args)
    print(cron_mod.install(cfg.root, args.time, cfg.read_day))
    print(dim("4 consecutive cron Fridays unlock the newsletter. Leave it alone."))
    return 0


def cmd_cron_uninstall(args) -> int:
    _config(args)  # validate workspace
    print(cron_mod.uninstall())
    return 0


def cmd_cron_status(args) -> int:
    _config(args)
    s = cron_mod.status()
    if s["loaded"]:
        state = "loaded"
    elif s["installed"]:
        state = "installed, not loaded"
    else:
        state = "not installed"
    print(f"LaunchAgent: {state} ({s['path']})")
    return 0


def cmd_cron_show(args) -> int:
    cfg = _config(args)
    hour, minute = cron_mod.parse_hhmm(args.time)
    print("# launchd plist (macOS):")
    print(cron_mod.build_plist(cfg.root, hour, minute, cfg.read_day).decode())
    print("# crontab equivalent (linux):")
    print(cron_mod.crontab_line(cfg.root, hour, minute, cfg.read_day))
    return 0


# ---------------------------------------------------------------- parser

def _date_arg(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected YYYY-MM-DD, got {value!r}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="friday",
        description="curation → newsletter: scan all week by cron, read Friday afternoon.",
    )
    parser.add_argument(
        "--dir", help="workspace directory (default: walk up for digest.toml)"
    )
    parser.add_argument(
        "--version", action="version", version=f"friday-digest {__version__}"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("init", help="create a workspace (digest.toml + folders)")
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("scan", help="harvest arXiv, GitHub, and radar feeds")
    p.add_argument("--force", action="store_true", help="ignore feed etags")
    p.set_defaults(func=cmd_scan)

    p = sub.add_parser("add", help="capture a link (the compulsion outlet)")
    p.add_argument("url")
    p.add_argument("--note", help="why it matters")
    p.add_argument("--title", help="skip the title fetch")
    p.set_defaults(func=cmd_add)

    p = sub.add_parser("digest", help="assemble the digest markdown (manual run)")
    p.add_argument("--dry", action="store_true", help="print, record nothing")
    p.add_argument("--date", type=_date_arg, help="issue date (default: next Friday)")
    p.set_defaults(func=cmd_digest)

    p = sub.add_parser("run", help="scan + digest (what cron executes)")
    p.add_argument(
        "--cron", action="store_true", help="record this run as cron-generated"
    )
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("open", help="open the latest digest (Friday-gated)")
    p.add_argument("--now", action="store_true", help="I know it's not Friday")
    p.set_defaults(func=cmd_open)

    p = sub.add_parser("status", help="streak, unlock meter, counts, cron state")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("list", help="recent items")
    p.add_argument("--kind", choices=sorted(KIND_ICONS))
    p.add_argument("--kept", action="store_true")
    p.add_argument("--limit", type=int, default=30)
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("show", help="one item, all fields")
    p.add_argument("id", type=int)
    p.set_defaults(func=cmd_show)

    p = sub.add_parser("keep", help="keep item(s) for the newsletter")
    p.add_argument("ids", type=int, nargs="+")
    p.add_argument("--blurb", help="editor's note (single id)")
    p.add_argument(
        "--feature", action="store_true", help="make it the lead (single id)"
    )
    p.set_defaults(func=cmd_keep)

    p = sub.add_parser("unkeep", help="put item(s) back")
    p.add_argument("ids", type=int, nargs="+")
    p.set_defaults(func=cmd_unkeep)

    p = sub.add_parser("blurb", help="set the editor's note on an item")
    p.add_argument("id", type=int)
    p.add_argument("text", nargs="+")
    p.set_defaults(func=cmd_blurb)

    p = sub.add_parser("feature", help="mark the lead story")
    p.add_argument("id", type=int)
    p.add_argument("--off", action="store_true")
    p.set_defaults(func=cmd_feature)

    p = sub.add_parser("index", help="the known-repo index (scan diffs against it)")
    isub = p.add_subparsers(dest="index_command", required=True)
    q = isub.add_parser("import", help="import a checkout workspace dir or index .md")
    q.add_argument("path")
    q.set_defaults(func=cmd_index_import)
    q = isub.add_parser("add", help="add one owner/repo")
    q.add_argument("repo")
    q.set_defaults(func=cmd_index_add)
    q = isub.add_parser("list", help="list known repos")
    q.set_defaults(func=cmd_index_list)

    p = sub.add_parser("newsletter", help="the public stage (unlockable)")
    nsub = p.add_subparsers(dest="newsletter_command", required=True)
    q = nsub.add_parser("build", help="draft an issue from kept items")
    q.add_argument("--title")
    q.add_argument("--intro")
    q.add_argument("--date", type=_date_arg)
    q.add_argument("--override", action="store_true", help="ignore the unlock gate")
    q.set_defaults(func=cmd_nl_build)
    q = nsub.add_parser("preview", help="open the issue HTML in a browser")
    q.set_defaults(func=cmd_nl_preview)
    q = nsub.add_parser("publish", help="freeze the draft as published")
    q.add_argument("--override", action="store_true")
    q.set_defaults(func=cmd_nl_publish)
    q = nsub.add_parser("eml", help="write a ready-to-send .eml file")
    q.add_argument("--to", action="append", help="recipient (repeatable)")
    q.add_argument("--out")
    q.set_defaults(func=cmd_nl_eml)
    q = nsub.add_parser("send", help="send via SMTP (FRIDAY_SMTP_* env)")
    q.add_argument("--to", action="append")
    q.add_argument("--override", action="store_true")
    q.set_defaults(func=cmd_nl_send)

    p = sub.add_parser("cron", help="make Friday cron's job, not yours")
    csub = p.add_subparsers(dest="cron_command", required=True)
    q = csub.add_parser("install", help="install the launchd LaunchAgent (macOS)")
    q.add_argument("--time", default="13:00", help="HH:MM local (default 13:00)")
    q.set_defaults(func=cmd_cron_install)
    q = csub.add_parser("uninstall")
    q.set_defaults(func=cmd_cron_uninstall)
    q = csub.add_parser("status")
    q.set_defaults(func=cmd_cron_status)
    q = csub.add_parser(
        "show", help="print the plist + crontab line without installing"
    )
    q.add_argument("--time", default="13:00")
    q.set_defaults(func=cmd_cron_show)

    return parser
